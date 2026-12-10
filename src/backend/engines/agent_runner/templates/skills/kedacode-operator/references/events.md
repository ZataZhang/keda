# Read the local fact stream

Use `kc events --limit 50` for resumable NDJSON from local invocation, PRD lifecycle, and audit records. `--cursor <token>` resumes consumption; filters include `--repo-id`, `--issue`, `--run-id`, `--type`, and `--since`. `--format text` uses local time; NDJSON stays UTC. Bound `--follow` with `--max-events` or `--timeout`. The command only reads the local SQLite ledger.
