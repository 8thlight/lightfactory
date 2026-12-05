Review the change you just made the way a strict maintainer of this codebase would before merging it. Check it against the ticket: correctness, edge and error cases, concurrency, scope, fit with the surrounding code, and whether the tests prove the behavior the ticket asks for. Run the relevant tests.

Fix every problem you find, then run the tests again. If you find nothing to change, end your reply with exactly this line:

{{done}}
