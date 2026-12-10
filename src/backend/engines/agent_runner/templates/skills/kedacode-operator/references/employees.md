# Digital employees

Use the kc employee command to manage digital employees. An employee is a Virtual Actor with its own `employee:<id>` memory namespace. It sleeps until a message arrives, then handles messages one at a time.

- `kc employee create --id <id> --name <name> [--repo-id <repo>] [--workflow <workflow_id>] [--persona <text>] [--preset <name>]`
- `kc employee list --json` and `kc employee show <id> --json`
- `kc employee send <id> "<message>"` waits for the employee to handle the message; add `--detach` to only enqueue it.
- `kc employee history <id> [--limit N] --json`
- `kc employee webhook add <id> --direction outgoing --url <https URL>` or `--direction inbound`; `webhook list <id>`; `webhook remove <hook_id>`.

An employee with a workflow starts that workflow for each task and reports milestones, local artifacts, and `wait.human_review` requests in its channel. While it waits for review, a reply is treated as rework feedback, `/approve` approves, and `/rework <feedback>` requests rework explicitly. An employee without a workflow replies in conversation.

Exit codes: `3` when the employee does not exist, `5` when the ID already exists. See the repository guide `docs/guides/digital-employees.md` for the HTTP, SSE, and webhook contract.
