# KAFKA-21366: KIP-1388: Add a committed-offsets filter to ListGroups

Tools that replicate consumer group offsets across clusters, such as MirrorMaker 2 and the group offset sync in KIP-1279, list groups using `Admin.listGroups` and then fetch their offsets using `Admin.listConsumerGroupOffsets`. In large deployments, many groups may have members but no committed offsets, resulting in unnecessary OffsetFetch processing and additional load on group coordinators.

This issue tracks KIP-1388, which proposes adding a request-side filter to the ListGroups API (version 6) and a corresponding `ListGroupsOptions.requireCommittedOffsets(boolean)` option. When enabled, the filter allows the server to return only groups with at least one committed offset, reducing unnecessary offset fetches.

The KIP text follows.

---

# KIP-1388: Add a committed-offsets filter to ListGroups

## Status

**Current state:** Accepted

**Discussion thread:** here

**Vote thread: **here

**JIRA:** KAFKA-21366

Please keep the discussion on the mailing list rather than commenting on the wiki (wiki discussions get unwieldy fast).

## Motivation

Tools that replicate consumer group offsets between clusters typically use two RPCs, with client-side filtering in between:

- `Admin.listGroups(ListGroupsOptions.forConsumerGroups())` (the `ListGroups` RPC, sent to every broker) to enumerate the consumer groups on the source cluster.
- Apply a user-supplied group filter (an allow list, deny list or pattern) to the listed group ids.
- `Admin.listConsumerGroupOffsets(...)` (the `OffsetFetch` RPC, batched per group coordinator) for the groups that passed the filter.
MirrorMaker 2 does exactly this in `MirrorCheckpointConnector`, and the group offset synchronization in KIP-1279 (Cluster Mirroring) follows the same pattern. Other cross-cluster replication tools built on the Admin API do the same.

A group exists in the group coordinator while it has at least one member or at least one committed offset; a group with neither is removed by the periodic group cleanup. In some scenarios, a large number of the groups returned by `ListGroups` have members but no committed offsets at all. Typical examples are:

- consumers that disable auto-commit and never commit, for example because they store offsets outside Kafka, or because they are short-lived command-line consumers such as `kafka-console-consumer.sh`;
- consumers that have joined a group but have not committed yet, which is a permanent condition for applications that only read and never commit.
In some large deployments, we have seen thousands of such groups. For each of them, the replication tool still fetches offsets, receives nothing and discards the group. `OffsetFetch` can carry several groups per request to a coordinator, but every offset-less group still costs coordinator work, response bytes and client-side handling.

`ListGroups` already supports server-side filtering by group state (KIP-518) and by group type (KIP-848). The group coordinator holds both the group metadata and the committed offsets of a group in the same coordinator shard, so it can answer "does this group have any committed offsets?" with a local lookup while it builds the `ListGroups` response. This KIP adds that filter.

The change is deliberately made to the newer `Admin.listGroups` API introduced by KIP-1043 and not to `Admin.listConsumerGroups`, which has been deprecated since 4.1.

## Public Interfaces

#### Client API changes

##### ListGroupsOptions

A new filter is added to `org.apache.kafka.clients.admin.ListGroupsOptions`.

```java
@InterfaceAudience.Public
public class ListGroupsOptions extends AbstractOptions {

    /**
     * If set to true, only groups that have at least one committed offset will be returned by listGroups().
     * Otherwise, groups are returned whether or not they have committed offsets.
     * This operation is supported by brokers with version 4.5.0 or later.
     */
    public ListGroupsOptions requireCommittedOffsets(boolean requireCommittedOffsets);

    /**
     * Returns true if only groups with committed offsets are requested.
     */
    public boolean requireCommittedOffsets();
}
```

The default value is `false` , which preserves the existing behavior.

Example: list all consumer groups that have committed offsets.

```java
Collection groups = admin.listGroups(
    ListGroupsOptions.forConsumerGroups().requireCommittedOffsets(true)
).all().get();
```

`all()` is used so that a broker that does not support the filter fails the call instead of silently returning a partial listing (see the compatibility section).

No changes are made to `Admin`, `ListGroupsResult` or `GroupListing`.

#### Kafka protocol changes

##### ListGroups API

The `ListGroups` API is bumped to version 6. The request gains one field. The response is unchanged, and its version is bumped only to keep request and response versions aligned.

###### Request schema

```json
{
  "apiKey": 16,
  "type": "request",
  "listeners": ["broker"],
  "name": "ListGroupsRequest",
  // Version 1 and 2 are the same as version 0.
  //
  // Version 3 is the first flexible version.
  //
  // Version 4 adds the StatesFilter field (KIP-518).
  //
  // Version 5 adds the TypesFilter field (KIP-848).
  //
  // Version 6 adds the RequireCommittedOffsets field (KIP-1388).
  "validVersions": "0-6",
  "flexibleVersions": "3+",
  "headerVersions": {
    "0-2": "1",
    "3+": "2"
  },
  "fields": [
    { "name": "StatesFilter", "type": "[]string", "versions": "4+",
      "about": "The states of the groups we want to list. If empty, all groups are returned with their state." },
    { "name": "TypesFilter", "type": "[]string", "versions": "5+",
      "about": "The types of the groups we want to list. If empty, all groups are returned with their type." },
    { "name": "RequireCommittedOffsets", "type": "bool", "versions": "6+", "default": "false",
      "about": "If true, only groups that have at least one committed offset are returned. If false, groups are returned whether or not they have committed offsets." }
  ]
}
```

###### Response schema

```json
{
  "apiKey": 16,
  "type": "response",
  "name": "ListGroupsResponse",
  // Version 1 adds the throttle time.
  //
  // Starting in version 2, on quota violation, brokers send out
  // responses before throttling.
  //
  // Version 3 is the first flexible version.
  //
  // Version 4 adds the GroupState field (KIP-518).
  //
  // Version 5 adds the GroupType field (KIP-848).
  //
  // Version 6 is the same as version 5 (KIP-1388).
  "validVersions": "0-6",
  "flexibleVersions": "3+",
  "headerVersions": {
    "0-2": "0",
    "3+": "1"
  },
  "fields": [
    { "name": "ThrottleTimeMs", "type": "int32", "versions": "1+", "ignorable": true,
      "about": "The duration in milliseconds for which the request was throttled due to a quota violation, or zero if the request did not violate any quota." },
    { "name": "ErrorCode", "type": "int16", "versions": "0+",
      "about": "The error code, or 0 if there was no error." },
    { "name": "Groups", "type": "[]ListedGroup", "versions": "0+",
      "about": "Each group in the response.", "fields": [
      { "name": "GroupId", "type": "string", "versions": "0+", "entityType": "groupId",
        "about": "The group ID." },
      { "name": "ProtocolType", "type": "string", "versions": "0+",
        "about": "The group protocol type." },
      { "name": "GroupState", "type": "string", "versions": "4+", "ignorable": true,
        "about": "The group state name." },
      { "name": "GroupType", "type": "string", "versions": "5+", "ignorable": true,
        "about": "The group type name." }
    ]}
  ]
}
```

No new error codes are introduced.

## Proposed Changes

#### Group coordinator

When a `ListGroups` request has `RequireCommittedOffsets` set to `true`, the group coordinator returns only groups with at least one committed offset. This condition is combined with the existing state and type filters using AND semantics.

A group matches if the committed state of its group coordinator contains a committed offset for at least one topic partition of that group. The offset predicate and the existing state filter are evaluated consistently against the coordinator’s committed state.

Pending transactional offsets do not count because the transaction may still abort. A group with only pending offsets becomes eligible once the transaction commits and the resulting offsets take effect in the coordinator’s committed state. A group with an existing committed offset continues to match even if it also has pending transactional offsets.

| Group’s offset state | Matches |
|---|---|
| At least one committed offset, whether or not pending transactional offsets also exist | Yes |
| Only pending transactional offsets | No |
| Neither committed nor pending offsets | No |

Offsets eligible for expiration continue to count until their deletion takes effect in the coordinator’s committed state. Once deletion of the last committed offset takes effect, the group no longer matches.

The predicate concerns stored committed offsets, not the offsets visible to a particular caller through `OffsetFetch`, which also applies authorization and stability checks.

The coordinator creates group metadata when processing an offset commit for an unknown group ID, so offset-only groups are included in the group metadata that `ListGroups` enumerates. The new filter adds a per-group in-memory existence check; it does not enumerate the group’s topic partitions or require additional external I/O.

The filter considers only offsets stored by the group coordinator. It is applicable to Classic, Consumer, and Streams groups. Share-group consumption state is maintained separately by the share coordinator and does not count toward this predicate. Share groups therefore do not match, and `ListGroupsOptions.forShareGroups().requireCommittedOffsets(true)` returns an empty result. Querying share-group consumption state is outside the scope of this KIP.

#### Admin client

`ListGroupsOptions` gets a new option. When it is set, the admin client sets the new field in the `ListGroups` request. The request is sent with version 6 or later. If a broker does not support version 6, the request to that broker fails with `UnsupportedVersionException`, because the client cannot emulate the filter without fetching the offsets of every group, which is exactly the cost this KIP removes. The field is deliberately not ignorable; see Rejected Alternatives. `listGroups` is asynchronous and fans out to every broker, so this failure surfaces through `ListGroupsResult`: `all()` completes exceptionally with the first failure, `errors()` contains one `Throwable` per failed broker, and `valid()` contains the groups from the brokers that succeeded. When the option is not set, the request is unchanged and continues to work with brokers of any version supported by the client.

The authorization model of `ListGroups` is unchanged: a principal with `DESCRIBE` on the cluster receives all groups, otherwise only groups the principal has `DESCRIBE` on. The new filter only removes groups from that set. Note that this exposes one additional bit of information per listed group, namely whether the group has committed offsets, to any principal that can list the group. A principal with cluster `DESCRIBE` but without `DESCRIBE` on a given group can learn this bit although `OffsetFetch` for that group would be denied. The filter does not reveal which topics have offsets or the offset values themselves, which continue to require `DESCRIBE` on the group and on the topics. We consider this acceptable because the existence of committed offsets is comparable to the group state and group type that `ListGroups` already returns, but we call it out explicitly for review.

#### MirrorMaker 2 adoption

`Admin.listGroups(ListGroupsOptions.forConsumerGroups()).valid()`. To adopt the filter while preserving its existing handling of partial results, MM2 could enable `requireCommittedOffsets(true)` and inspect `errors()` on the same `ListGroupsResult`. Without this check, groups hosted by brokers that do not support the filter would be silently omitted.

If any error is an `UnsupportedVersionException`, MM2 would retry the listing once with only this option disabled, preserving all other filters. The retry result would replace the initial result for that discovery round, with errors handled according to MM2’s existing policy and no further compatibility retry. The existing group filtering, offset lookup and topic filtering would remain in place.

This section describes how MM2 can adopt the new API. Changes to MM2 itself are not proposed in this KIP.

Command-line tools

No command-line tool changes are proposed. `kafka-groups.sh --list` and `kafka-consumer-groups.sh --list` continue to list all groups.

## Compatibility, Deprecation, and Migration Plan

- **Existing clients against new brokers:** unaffected. Clients that send `ListGroups` version 5 or earlier do not set the new field, and the broker treats the filter as disabled.
- **New clients against existing brokers:** unaffected unless the new option is used. `ListGroupsOptions.requireCommittedOffsets(true)` requires `ListGroups` version 6. Against a broker that does not support version 6 the request to that broker fails with `UnsupportedVersionException`, consistent with how the states filter from KIP-518 behaves against brokers that predate it. Because `listGroups` is asynchronous, the exception is not thrown by the method call; it is the cause of the `ExecutionException` from `all().get()`, and it appears in `errors()`. Callers that must support older brokers should check that the cause is `UnsupportedVersionException` (the same exception can also come from another unsupported filter, so the retry can fail again and that failure must propagate) and then retry the listing without `requireCommittedOffsets`, keeping their state, type and protocol-type filters. Callers that use `valid()` must also inspect `errors()`, otherwise an unsupported broker looks like a broker with no groups.
- **Behavior of existing calls:** the default value of the option is `false`, so the set of groups returned by `Admin.listGroups` and the command-line tools does not change.
- **Deprecation:** nothing is deprecated. The option is intentionally not added to the deprecated `Admin.listConsumerGroups` API or `ListConsumerGroupsOptions`.
- **Mixed-version clusters:** `Admin.listGroups` sends one `ListGroups` request to every broker and negotiates the version per broker. During a rolling upgrade some brokers support version 6 and some do not. The requests to the older brokers fail with `UnsupportedVersionException`; `all()` fails, `errors()` reports one failure per such broker, and `valid()` contains only the groups from the upgraded brokers. A tool that needs a complete listing must therefore either fail closed on `all()` or, for that round, retry with only the committed-offset filter disabled and every other option unchanged, as described above. It must not treat `valid()` alone as complete.

## Test Plan

Unit tests for the group coordinator (`GroupMetadataManager` / `GroupCoordinatorShard`) that verify the filter in combination with the states and types filters, for groups with committed offsets, groups with no offsets, groups with only pending transactional offsets, groups with both committed and pending transactional offsets, and groups whose offsets have expired but have not been cleaned up yet. Verify that a pending-only group becomes eligible after its transaction commits and the offsets take effect in committed state, and remains ineligible after abort if it has no other committed offsets.

Unit tests for `ListGroupsRequest` that verify the new field is rejected when the negotiated version is below 6 and the option is set, including when the types filter names only classic and consumer groups and would otherwise be downgraded, so that the new check is not bypassed by that early return; and that the request is unchanged when the option is not set.

`KafkaAdminClient` unit tests for `listGroups` with the new option, including the `UnsupportedVersionException` path.

Integration tests in the admin client integration test suite that create a consumer group with committed offsets and a consumer group with active members that never commit, and verify that only the former is returned when the option is set and both are returned otherwise.

Coordinator tests that verify the filter is evaluated against committed state: an offset insertion or deletion that has not yet taken effect in that state does not change the listing result.

Coordinator tests that a share group is never returned when the filter is set, and that a streams group with committed offsets is returned.

Authorization integration tests: a principal with cluster `DESCRIBE` only, and a principal with `DESCRIBE` on some groups only, receive the filtered subset of the groups they are allowed to list.

Mixed-version tests: with the filter set, `all()` fails and `errors()` reports the brokers that do not support version 6, while `valid()` contains the groups from the brokers that do.

Protocol compatibility tests for the new `ListGroups` version.

### Rejected Alternatives

#### Extend `Admin.listConsumerGroupOffsets` / `OffsetFetch` to return the offsets of all groups

This would replace the two-step pattern with a single call. It is a much larger change: `OffsetFetch` is addressed to a specific group coordinator and routed by group id, so an "all groups" variant would need a new routing model, pagination for potentially very large responses, and a way to express the group filter that replication tools apply between the two steps. The two-step approach also lets the tool filter groups before any offsets are fetched. Filtering out offset-less groups in `ListGroups` solves the practical problem with a one-field change.

#### Add the filter to the deprecated `Admin.listConsumerGroups` API

`listConsumerGroups` and `ListConsumerGroupsOptions` have been deprecated since 4.1 in favor of `listGroups` (KIP-1043). New functionality should only be added to the replacement API.

#### Return a `hasCommittedOffsets` flag per group in the `ListGroups` response instead of a request filter

A response flag would let clients filter locally and would also be useful for tooling that displays groups. However, it does not reduce the size of the response for the replication use case, and the filtering use case is the one with the demonstrated cost. A response field can be added by a later KIP if a use case for it appears; the request filter proposed here does not prevent that.

#### Use the existing states filter

Group state does not indicate whether a group has committed offsets. Groups with active members may or may not have committed offsets, and those groups are exactly the ones replication tools must inspect. Groups in the `Empty` state usually have committed offsets, because the periodic group cleanup removes groups that have neither members nor offsets, but there is a window of up to `offsets.retention.check.interval.ms` where an `Empty` group has no offsets.

#### Make the filter a tri-state (all groups / only with offsets / only without offsets)

There is no known use case for listing only groups without committed offsets. A boolean keeps the API small. If such a use case appears, a new field can be added in a later version.

#### Add `--with-committed-offsets` to `kafka-groups.sh --list`

The motivating use case is programmatic. Keeping the tools unchanged keeps this KIP small. A tool flag can be added later without a protocol change.

#### Make the new request field ignorable

If `RequireCommittedOffsets` were marked `"ignorable": true`, the admin client would send version 5 to an older broker and that broker would return every group, so no caller-side handling would be needed. This was considered and rejected for two reasons. First, the admin client fails strictly whenever an option cannot be expressed in the negotiated protocol version, for example the states filter on `ListGroups`, `requireStable` on `OffsetFetch` and `includeAuthorizedOperations` on `Metadata`, and this filter should behave the same way. Second, the response has no way to indicate that the filter was not applied, so a caller could neither detect nor log that it was not getting the benefit; the exception is the only signal it has. The only silent downgrade in `ListGroupsRequest` today, for a types filter that names only classic and consumer groups, is lossless because older brokers have no other group types. Dropping this filter would not be lossless.

#### Return an error when the filter is used with share groups

Share groups do not commit offsets to the group coordinator, so they do not match this filter. Rejecting queries that include share groups would also affect queries with no types filter or with multiple group types. Rejecting only explicitly share-only queries would introduce a special case. We instead apply the same predicate to every group type: share-only queries return no groups, and mixed-type queries exclude share groups.

