# core-agent

A Python backend that wakes on a timer or on request, claims queued tasks, and stores each job's steps and output in SQLite. The Next.js dashboard lets operators queue content-creator tasks, monitor activity, and preview completed drafts. It does not publish to social media.

## Run locally

From the repository root, with Python 3.12:

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
export AGENT_API_TOKEN="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
# Set LLM_API_KEY to the deployment's proxy key in your environment/secret manager.
# Set LLM_ENDPOINT to an HTTPS or loopback-tunnel URL for the proxy.
python -m core_agent
```

The default endpoint is `http://88.198.0.179/proxy.php`, using `gpt-oss-20b`.
`LLM_API_KEY` is required and sent in the `X-API-Key` header, not the `Authorization` header.
Do not put the key in source control or browser configuration. Rotate any key exposed in a
comment or log. The supplied HTTP endpoint transmits credentials and task data without
encryption: configure `LLM_ENDPOINT` with an HTTPS or private-tunnel proxy URL for secure deployment.
Remote HTTP is blocked by default. If you deliberately choose the documented public HTTP
endpoint, set `LLM_ALLOW_INSECURE_HTTP=true` to acknowledge that the key and task data will be
sent unencrypted. A tunnel with a loopback URL is permitted without that override.
Redirects are rejected to prevent forwarding credentials to another endpoint.

### GPT-OSS model contract and context

Requests use ordinary `system`/`user` messages with plain-string content; the model server
applies its GPT-OSS chat template (the client does not build Harmony tokens). Sampling uses
`temperature=1.0`, `top_p=1.0`, and `top_k=0`. The client asks for exactly one JSON object
in the prompt, without a `response_format` or schema wrapper. Only the final `message.content`
is parsed; reasoning/debug fields are not replayed or stored as step history.

Every call carries a task envelope with `job_type`, `task` (prompt, parameters, data),
`workflow`, `current_step`, and ordered `previous_steps` entries (`step`, `result`).
Only validated, completed outputs enter that history; no cross-task conversation is reused.
The fixed workflow remains plan → search → evaluate → write. The search passes at most the
20 highest-ranked locations; the model sees IDs, descriptions, and image descriptions rather
than image URLs or embedded media. Full selected media and sources remain in stored results.

The configured 128k context window includes input and completion. `LLM_MAX_TOKENS` defaults to
8192, reserving output space for reasoning and the JSON answer. Without adding a tokenizer,
the client conservatively bounds input by its UTF-8 byte length plus 1024 tokens for message
framing. This intentionally rejects some inputs that would fit using an exact tokenizer.
Oversized input fails explicitly rather than silently truncating the task or prior results.
Malformed JSON, non-object answers, and truncated completions also fail the task with a
persisted error; no automatic retry can duplicate a job's side effects. Prior completed steps
remain available through the task API.

## Submit a task and read the drafts

With the same `AGENT_API_TOKEN` available in your client shell:

```sh
auth=$(printf '%s %s' Bearer "$AGENT_API_TOKEN")
curl -sS http://localhost:8000/tasks \
  -H "Authorization: ${auth}" -H 'Content-Type: application/json' \
  -d '{"job_type":"content-creator","prompt":"Create a post about public beaches","parameters":{"platforms":["instagram","facebook"],"content_type":"informative"},"data":{"audience":"families"}}'
```

`POST /tasks` returns HTTP 202 with an `id`. Only `job_type` and a non-empty `prompt` are required. The platforms and content type shown above are the defaults; `data` is optional JSON. To build a job history or preview a task:

```sh
curl -sS -H "Authorization: ${auth}" \
  'http://localhost:8000/tasks?job_type=content-creator&status=completed&limit=10&offset=0'
curl -sS -H "Authorization: ${auth}" http://localhost:8000/tasks/1  # use the returned id
```

The detail response includes `status` (`queued`, `running`, `completed`, or `failed`), ordered `steps`, and either a `result` or an `error` when finished. `result.posts` contains one draft per requested platform with `platform`, `caption`, `location_id`, `source`, and an optional `image` object (`id`, `description`, `url`, `source`). No suitable location yields an empty list rather than an invented location. A failed task retains already recorded steps.

### Follow a running job

`GET /tasks?status=running` lists active tasks. `GET /events` returns the latest 50 lifecycle events, oldest first. Poll `GET /events?after=123` with the last seen event ID for the next page; `limit` accepts 1–100. Each event identifies the task, job type, status, timestamp, and (for finished steps) step name. Read `/tasks/{id}` for the actual step outputs. Events are recorded from the time of upgrade; older completed tasks remain available in history.

### Run the dashboard

With the backend running, use Node 22 in a second shell. Set `AGENT_API_TOKEN` to the same value as the backend and `DASHBOARD_PASSWORD` to a separate strong password. Then run:

```sh
cd frontend
npm ci
export AGENT_API_URL=http://127.0.0.1:8000
npm run dev
```

Open `http://localhost:3000` and sign in with username `agent` and your dashboard password. On **Content creator**, enter a prompt, choose the draft settings, and submit the task. The confirmation shows its queue ID. Submission does not wake the worker. Completed tasks and their draft previews remain available on the same page.

To process pending work before the scheduled interval, use the wake control on the dashboard. It requests a queue check from the existing worker; if a batch is already running, the next check follows that batch. The normal batch size and interval still apply. API clients can request the same check with an authenticated `POST /worker/wake`; HTTP 202 acknowledges the signal, not job completion. Follow actual progress in the activity stream.

The Next.js server makes authenticated backend requests on the operator's behalf. Only give the dashboard password to users permitted to enqueue tasks and wake the worker. Do not prefix any credentials with `NEXT_PUBLIC_`.

## How a job runs

The worker processes at most `BATCH_SIZE` tasks in submission order, then waits `WAKE_INTERVAL_SECONDS` before checking again. Each job is a callable with its own tools and instructions. Content creation uses four fixed steps; the model chooses the search terms and content, not executable tools:

1. **Plan:** send the task, parameters, and data with the main system prompt and job instructions to generate search queries.
2. **Search:** rank entries from the mock JSON catalog using those terms.
3. **Evaluate:** ask the model to select a matching location and, by description, an image. Check the returned IDs against the search results.
4. **Write:** draft a caption for each requested platform using the accumulated results. Attach catalog sources and media in code.

To add a job, put its handler under `jobs/` and register its handler and parameter validator in `core_agent/__main__.py`. A handler receives `(task, record_step)`, calls `record_step(name, json_result)` as work completes, and returns a JSON-serializable final result.

## Deploy on Coolify

Choose the **Dockerfile** build pack and container port **8000**. Configure `AGENT_API_TOKEN` and `LLM_API_KEY` as runtime secrets. Optionally override the proxy URL and model using `LLM_ENDPOINT` and `LLM_MODEL`. Keep both keys server-side; do not embed them in frontend JavaScript. Enable HTTPS on the public domain. The unauthenticated health check is `GET /health`; it checks the worker thread, not the LLM provider.

Mount persistent storage at **`/app/var`**, writable by container UID `10001`. Use **one running instance per database** and stop the previous instance before starting its replacement. On startup, queued tasks remain queued and previously running tasks are marked failed, not replayed. Resubmit an interrupted task explicitly if appropriate.

For the optional dashboard, create a second Coolify resource from the same repository with base directory `/frontend`, its Dockerfile, and port **3000**. Set `AGENT_API_URL` to the backend's reachable origin (not `localhost` across containers), plus the two dashboard runtime secrets described above. Use HTTPS for the dashboard's domain: it uses HTTP Basic authentication. The frontend does not mount the SQLite volume.

| Optional variable | Default | Purpose |
| --- | --- | --- |
| `LLM_ENDPOINT` | `http://88.198.0.179/proxy.php` | Full proxy URL; use HTTPS/private tunnel for secure transport |
| `LLM_MODEL` | `gpt-oss-20b` | Model served by the proxy |
| `LLM_MAX_TOKENS` | `8192` | Completion budget, including reasoning, within the 128k window |
| `LLM_ALLOW_INSECURE_HTTP` | unset | Set to `true` only to explicitly permit unencrypted remote HTTP |
| `WAKE_INTERVAL_SECONDS` | `60` | Wait between batches |
| `BATCH_SIZE` | `5` | Maximum tasks processed per wake-up |
| `PORT` | `8000` | HTTP listen port |
| `DATABASE_PATH` | `var/agent.sqlite3` (`/app/var/agent.sqlite3` in Docker) | SQLite file |
| `CATALOG_PATH` | bundled `data/locations.json` | Location catalog loaded at startup |

Run the offline tests with `python -m unittest discover -s tests -v`. They use a fake model and do not require provider credentials.
