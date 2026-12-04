"""SQLite task storage and a synchronous, single-worker polling loop."""

import json
import math
import sqlite3
import threading
import traceback


_NOW = "strftime('%Y-%m-%dT%H:%M:%fZ','now')"
_SUMMARY = "id, job_type, prompt, status, created_at, started_at, finished_at, error"


def _encode(value):
    return json.dumps(value, allow_nan=False)


class Store:
    """Thread-safe task store. Handlers never run inside database transactions."""

    def __init__(self, path):
        self._lock = threading.Lock()
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.executescript(f"""
            PRAGMA foreign_keys = ON;
            CREATE TABLE IF NOT EXISTS tasks (
                id INTEGER PRIMARY KEY,
                job_type TEXT NOT NULL,
                prompt TEXT NOT NULL,
                parameters TEXT NOT NULL,
                data TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'queued'
                    CHECK(status IN ('queued','running','completed','failed')),
                created_at TEXT NOT NULL DEFAULT ({_NOW}),
                started_at TEXT,
                finished_at TEXT,
                result TEXT,
                error TEXT
            );
            CREATE INDEX IF NOT EXISTS tasks_by_status ON tasks(status, id);
            CREATE TABLE IF NOT EXISTS steps (
                id INTEGER PRIMARY KEY,
                task_id INTEGER NOT NULL REFERENCES tasks(id),
                name TEXT NOT NULL,
                result TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT ({_NOW})
            );
            CREATE INDEX IF NOT EXISTS steps_by_task ON steps(task_id, id);
            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY,
                task_id INTEGER NOT NULL REFERENCES tasks(id),
                job_type TEXT NOT NULL,
                status TEXT NOT NULL,
                step TEXT,
                created_at TEXT NOT NULL DEFAULT ({_NOW})
            );
            CREATE TRIGGER IF NOT EXISTS task_created_event AFTER INSERT ON tasks
            BEGIN
                INSERT INTO events(task_id,job_type,status)
                VALUES(NEW.id,NEW.job_type,NEW.status);
            END;
            CREATE TRIGGER IF NOT EXISTS task_status_event AFTER UPDATE OF status ON tasks
            WHEN OLD.status != NEW.status
            BEGIN
                INSERT INTO events(task_id,job_type,status)
                VALUES(NEW.id,NEW.job_type,NEW.status);
            END;
            CREATE TRIGGER IF NOT EXISTS step_event AFTER INSERT ON steps
            BEGIN
                INSERT INTO events(task_id,job_type,status,step)
                SELECT id,job_type,status,NEW.name FROM tasks WHERE id=NEW.task_id;
            END;
        """)

    def close(self):
        with self._lock:
            self._db.close()

    def enqueue(self, job_type, prompt, parameters, data):
        with self._lock, self._db:
            return self._db.execute(
                "INSERT INTO tasks(job_type,prompt,parameters,data) VALUES(?,?,?,?)",
                (job_type, prompt, _encode(parameters), _encode(data)),
            ).lastrowid

    @staticmethod
    def _decode(row):
        task = dict(row)
        for field in ("parameters", "data", "result"):
            if task[field] is not None:
                task[field] = json.loads(task[field])
        return task

    def get(self, id):
        with self._lock, self._db:
            # Keep task state and its steps in the same read snapshot.
            self._db.execute("BEGIN")
            row = self._db.execute("SELECT * FROM tasks WHERE id=?", (id,)).fetchone()
            if row is None:
                return None
            task = self._decode(row)
            task["steps"] = [
                {**dict(step), "result": json.loads(step["result"])}
                for step in self._db.execute(
                    "SELECT name,result,created_at FROM steps WHERE task_id=? ORDER BY id",
                    (id,),
                )
            ]
            return task

    def list_tasks(self, job_type=None, status=None, limit=50, offset=0):
        if not isinstance(limit, int) or not isinstance(offset, int) or min(limit, offset) < 0:
            raise ValueError("limit and offset must be nonnegative integers")
        filters = {k: v for k, v in (("job_type", job_type), ("status", status)) if v is not None}
        where = " WHERE " + " AND ".join(f"{key}=?" for key in filters) if filters else ""
        with self._lock:
            return [dict(row) for row in self._db.execute(
                f"SELECT {_SUMMARY} FROM tasks{where} ORDER BY id DESC LIMIT ? OFFSET ?",
                (*filters.values(), limit, offset),
            )]

    def list_events(self, after=None, limit=50):
        fields = "id, task_id, job_type, status, step, created_at"
        with self._lock:
            if after is None:
                latest = self._db.execute(
                    f"SELECT {fields} FROM events ORDER BY id DESC LIMIT ?", (limit,)
                ).fetchall()
                return [dict(row) for row in reversed(latest)]
            return [dict(row) for row in self._db.execute(
                f"SELECT {fields} FROM events WHERE id>? ORDER BY id LIMIT ?", (after, limit)
            )]

    def _recover(self):
        # A previous process may already have produced side effects: don't replay.
        with self._lock, self._db:
            self._db.execute(
                f"UPDATE tasks SET status='failed',finished_at={_NOW},error=? WHERE status='running'",
                ("Worker interrupted before completion",),
            )

    def _claim(self):
        with self._lock, self._db:
            self._db.execute("BEGIN IMMEDIATE")
            row = self._db.execute(
                "SELECT id FROM tasks WHERE status='queued' ORDER BY id LIMIT 1"
            ).fetchone()
            if row is None:
                return None
            self._db.execute(
                f"UPDATE tasks SET status='running',started_at={_NOW} WHERE id=?", (row["id"],)
            )
            task = self._decode(self._db.execute(
                "SELECT * FROM tasks WHERE id=?", (row["id"],)
            ).fetchone())
            task["steps"] = []
            return task

    def _step(self, id, name, result):
        with self._lock, self._db:
            self._db.execute(
                "INSERT INTO steps(task_id,name,result) VALUES(?,?,?)", (id, name, _encode(result))
            )

    def _finish(self, id, result=None, error=None):
        with self._lock, self._db:
            self._db.execute(
                f"UPDATE tasks SET status=?,result=?,error=?,finished_at={_NOW} WHERE id=?",
                ("completed" if error is None else "failed",
                 _encode(result) if error is None else None, error, id),
            )


class Worker(threading.Thread):
    """Run at most batch_size FIFO tasks per poll. Run only one worker per database."""

    def __init__(self, store, jobs, interval, batch_size):
        super().__init__(name="queue-worker")
        if not math.isfinite(interval) or interval <= 0:
            raise ValueError("interval must be positive and finite")
        if not isinstance(batch_size, int) or batch_size < 1:
            raise ValueError("batch_size must be a positive integer")
        self.store = store
        self.jobs = jobs
        self.interval = interval
        self.batch_size = batch_size
        self._control = threading.Condition()
        self._stopping = False
        self._wake_pending = False

    def request_wake(self):
        with self._control:
            if self._stopping or not self.is_alive():
                return False
            self._wake_pending = True
            self._control.notify()
            return True

    def stop(self):
        with self._control:
            self._stopping = True
            self._control.notify()

    def _execute(self, task):
        id = task["id"]
        try:
            job_type = task["job_type"]
            if job_type not in self.jobs:
                raise ValueError(f"Unknown job type: {job_type}")
            output = self.jobs[job_type](task, lambda name, result: self.store._step(id, name, result))
            self.store._finish(id, result=output)
        except Exception as exc:
            # format_exception_only also tolerates exceptions with broken __str__.
            diagnostic = "".join(traceback.format_exception_only(type(exc), exc)).rstrip()
            self.store._finish(id, error=diagnostic.encode("utf-8", "backslashreplace").decode())

    def run(self):
        self.store._recover()
        while True:
            for _ in range(self.batch_size):
                with self._control:
                    if self._stopping:
                        return
                    task = self.store._claim()
                if task is None:
                    break
                self._execute(task)
            with self._control:
                self._control.wait_for(lambda: self._stopping or self._wake_pending, self.interval)
                self._wake_pending = False
