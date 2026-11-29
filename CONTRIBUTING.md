# Contributing

1. Branch from `main`: `feature/<what>` or `fix/<what>`. `main` only changes through a pull request.
2. `make install`, make your change, `make check`.
3. A new tool comes with: its entry in aegis-guard's policy pack, a test of what it returns, and a test of what it
   refuses. A tool that changes something must be marked `change`. If in doubt, it is `change`.
4. No tool may read Secrets, run commands in pods, or delete.
5. The `ci` and `security` checks must be green, including the job against a real cluster.

No secrets in the repository, in tests either. Tests make their own keys when they run.
