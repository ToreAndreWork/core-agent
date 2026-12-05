"""JSON API for submitting tasks and reading their events, steps and results."""

import hmac
import json
import re
from http import HTTPStatus
from urllib.parse import parse_qs


MAX_BODY = 64 * 1024


def application(store, validators, token, worker):
    expected = ("Bearer " + token).encode()

    def handle(env):
        path, method = env["PATH_INFO"], env["REQUEST_METHOD"]
        if path == "/health" and method == "GET":
            return (200, {"status": "ok"}) if worker.is_alive() else (503, {"status": "worker stopped"})
        if not hmac.compare_digest(env.get("HTTP_AUTHORIZATION", "").encode(), expected):
            return 401, {"error": "Authorization required"}
        if path == "/worker/wake" and method == "POST":
            if worker.request_wake():
                return 202, {"status": "requested"}
            return 503, {"status": "worker stopped"}
        if path == "/tasks" and method == "POST":
            if env.get("CONTENT_TYPE", "").split(";")[0].strip().lower() != "application/json":
                return 415, {"error": "Expected application/json"}
            try:
                length = int(env.get("CONTENT_LENGTH") or "0")
                if length > MAX_BODY:
                    return 413, {"error": "Request too large"}
                if length <= 0:
                    raise ValueError("Empty body")
                task = json.loads(env["wsgi.input"].read(length))
                if not isinstance(task, dict):
                    raise ValueError("Expected a task object")
                # Reject non-finite numbers and lone surrogates before persisting.
                json.dumps(task, ensure_ascii=False, allow_nan=False).encode("utf-8")
                kind, prompt = task.get("job_type"), task.get("prompt")
                if not isinstance(kind, str) or kind not in validators:
                    raise ValueError("Unknown job_type")
                if not isinstance(prompt, str) or not prompt.strip():
                    raise ValueError("Expected a non-empty prompt")
                params = task.get("parameters", {})
                if not isinstance(params, dict):
                    raise ValueError("Expected a parameters object")
                validators[kind](params)
            except (UnicodeError, RecursionError):
                return 400, {"error": "Invalid JSON"}
            except ValueError as exc:
                return 400, {"error": str(exc)}
            task_id = store.enqueue(kind, prompt.strip(), params, task.get("data"))
            return 202, {"id": task_id}
        if path == "/events" and method == "GET":
            try:
                query = parse_qs(env.get("QUERY_STRING", ""), keep_blank_values=True,
                                 max_num_fields=2)
                after = int(query["after"][0]) if "after" in query else None
                limit = int(query.get("limit", ["50"])[0])
                if not 1 <= limit <= 100 or (after is not None and not 0 <= after < 2**63):
                    raise ValueError
            except ValueError:
                return 400, {"error": "Invalid pagination or query"}
            return 200, {"events": store.list_events(after=after, limit=limit)}
        if path == "/tasks" and method == "GET":
            try:
                query = parse_qs(env.get("QUERY_STRING", ""), max_num_fields=4)
                limit = int(query.get("limit", ["50"])[0])
                offset = int(query.get("offset", ["0"])[0])
                if not (1 <= limit <= 100 and 0 <= offset < 2**63):
                    raise ValueError
            except ValueError:
                return 400, {"error": "Invalid pagination or query"}
            return 200, {"tasks": store.list_tasks(
                job_type=query.get("job_type", [None])[0], status=query.get("status", [None])[0],
                limit=limit, offset=offset,
            )}
        match = re.fullmatch(r"/tasks/([1-9][0-9]{0,18})", path)
        if match and method == "GET" and int(match[1]) < 2**63:
            task = store.get(int(match[1]))
            if task is not None:
                return 200, task
        return 404, {"error": "Not found"}

    def app(env, start_response):
        code, result = handle(env)
        payload = json.dumps(result).encode()
        start_response(f"{code} {HTTPStatus(code).phrase}", [
            ("Content-Type", "application/json"), ("Content-Length", str(len(payload))),
            ("Cache-Control", "no-store"),
        ])
        return [payload]

    return app
