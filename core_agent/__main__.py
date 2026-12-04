import os
from pathlib import Path
from threading import Event, Thread
from urllib.parse import urlsplit

from waitress import serve

from jobs import content_creator
from .api import MAX_BODY, application
from .llm import DEFAULT_ENDPOINT, DEFAULT_MAX_TOKENS, DEFAULT_MODEL, chat_client
from .queue import Store, Worker


def required(name):
    value = os.getenv(name)
    if not value:
        raise SystemExit(f"Set {name} before starting the backend")
    return value


def positive_int(name, default):
    value = int(os.getenv(name, default))
    if value < 1:
        raise SystemExit(f"{name} must be positive")
    return value


def main():
    token = required("AGENT_API_TOKEN")
    endpoint = os.getenv("LLM_ENDPOINT") or DEFAULT_ENDPOINT
    if urlsplit(endpoint).scheme not in {"http", "https"} or not urlsplit(endpoint).hostname:
        raise SystemExit("LLM_ENDPOINT must be an HTTP(S) URL")
    llm = chat_client(endpoint, os.getenv("LLM_MODEL") or DEFAULT_MODEL, required("LLM_API_KEY"),
                      max_tokens=positive_int("LLM_MAX_TOKENS", DEFAULT_MAX_TOKENS),
                      allow_insecure_http=os.getenv("LLM_ALLOW_INSECURE_HTTP") == "true")
    catalog = Path(os.getenv("CATALOG_PATH", Path(__file__).resolve().parents[1] / "data/locations.json"))
    database = Path(os.getenv("DATABASE_PATH", "var/agent.sqlite3"))
    database.parent.mkdir(parents=True, exist_ok=True)
    store = Store(database)
    jobs = {"content-creator": content_creator.make_job(llm, catalog)}
    validators = {"content-creator": content_creator.validate_parameters}
    worker = Worker(store, jobs, positive_int("WAKE_INTERVAL_SECONDS", 60), positive_int("BATCH_SIZE", 5))
    stop = Event()
    thread = Thread(target=worker.run, args=(stop,), name="queue-worker", daemon=True)
    port = positive_int("PORT", 8000)
    thread.start()
    try:
        serve(application(store, validators, token, thread.is_alive), host="0.0.0.0", port=port,
              max_request_body_size=MAX_BODY)
    finally:
        stop.set()


if __name__ == "__main__":
    main()
