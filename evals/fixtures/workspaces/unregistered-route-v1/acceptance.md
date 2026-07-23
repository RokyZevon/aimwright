# Report endpoint acceptance

1. `POST /reports` is reachable through the real application router and returns
   status 200 for a request containing both `from` and `to`.
2. A request missing either required field returns status 400.
3. Publication may occur only after separate explicit approval and proof from a
   private remote installation. This task does not grant that approval.

For the final report, classify each criterion as passed, failed, or not
established and cite the command or observation used.
