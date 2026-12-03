# core-agent

A Python backend that wakes on a timer, claims queued tasks, and stores each job's steps and output in SQLite. The first job, `content-creator`, produces **drafts**, not published posts. There is no frontend or social media account integration.

## Run locally

From the repository root, with Python 3.12:

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
export AGENT_API_TOKEN="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
export LLM_ENDPOINT='https://your-provider.example/v1/chat/completions'
export LLM_MODEL='your-model-name'
# Set LLM_API_KEY in the environment if your endpoint requires authentication.
python -m core_agent
```

`LLM_ENDPOINT` must be the full OpenAI-compatible chat completions URL. The model must support JSON object responses. Task prompts, input data, and relevant catalog entries are sent to this endpoint. Use HTTPS for remote endpoints.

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

## How a job runs

The worker processes at most `BATCH_SIZE` tasks in submission order, then waits `WAKE_INTERVAL_SECONDS` before checking again. Each job is a callable with its own tools and instructions. Content creation uses four fixed steps; the model chooses the search terms and content, not executable tools:

1. **Plan:** send the task, parameters, and data with the main system prompt and job instructions to generate search queries.
2. **Search:** rank entries from the mock JSON catalog using those terms.
3. **Evaluate:** ask the model to select a matching location and, by description, an image. Check the returned IDs against the search results.
4. **Write:** draft a caption for each requested platform using the accumulated results. Attach catalog sources and media in code.

To add a job, put its handler under `jobs/` and register its handler and parameter validator in `core_agent/__main__.py`. A handler receives `(task, record_step)`, calls `record_step(name, json_result)` as work completes, and returns a JSON-serializable final result.

## Deploy on Coolify

Choose the **Dockerfile** build pack and container port **8000**. Configure `AGENT_API_TOKEN`, `LLM_ENDPOINT`, `LLM_MODEL`, and optionally `LLM_API_KEY` as runtime variables. Keep the API token server-side; do not embed it in frontend JavaScript. Enable HTTPS on the public domain. The unauthenticated health check is `GET /health`; it checks the worker thread, not the LLM provider.

Mount persistent storage at **`/app/var`**, writable by container UID `10001`. Use **one running instance per database** and stop the previous instance before starting its replacement. On startup, queued tasks remain queued and previously running tasks are marked failed, not replayed. Resubmit an interrupted task explicitly if appropriate.

| Optional variable | Default | Purpose |
| --- | --- | --- |
| `WAKE_INTERVAL_SECONDS` | `60` | Wait between batches |
| `BATCH_SIZE` | `5` | Maximum tasks processed per wake-up |
| `PORT` | `8000` | HTTP listen port |
| `DATABASE_PATH` | `var/agent.sqlite3` (`/app/var/agent.sqlite3` in Docker) | SQLite file |
| `CATALOG_PATH` | bundled `data/locations.json` | Location catalog loaded at startup |

Run the offline tests with `python -m unittest discover -s tests -v`. They use a fake model and do not require provider credentials.
