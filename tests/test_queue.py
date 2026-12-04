import sqlite3
import threading
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from core_agent.queue import Store, Worker


def run_one_poll(worker):
    with patch.object(worker._control, "wait", side_effect=lambda timeout: worker.stop()) as wait:
        worker.run()
    wait.assert_called_once_with(worker.interval)


class QueueTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(__file__).with_name(f"queue-{uuid.uuid4()}.sqlite3")
        self.addCleanup(self.path.unlink, missing_ok=True)
        self.store = self.open_store()

    def open_store(self):
        store = Store(self.path)
        self.addCleanup(store.close)
        return store

    def enqueue(self, job_type="write"):
        return self.store.enqueue(job_type, "a prompt", {"count": 2}, ["α", False])

    def test_summaries_and_detail(self):
        first, second, third = self.enqueue(), self.enqueue("edit"), self.enqueue()
        self.assertIsNone(self.store.get(0))
        task = self.store.get(first)
        self.assertEqual(task["status"], "queued")
        self.assertEqual(task["data"], ["α", False])
        self.assertEqual(task["parameters"], {"count": 2})
        self.assertEqual(task["steps"], [])
        self.assertIsNone(task["result"])
        self.assertEqual([r["id"] for r in self.store.list_tasks()], [third, second, first])
        page = self.store.list_tasks(job_type="write", status="queued", limit=1, offset=1)
        self.assertEqual([r["id"] for r in page], [first])
        self.assertNotIn("steps", page[0])
        self.assertEqual(self.store.list_tasks(status="completed"), [])

    def test_batch_is_fifo_failures_isolated_and_outputs_durable(self):
        failed, unknown, invalid, good, later = (
            self.enqueue(t) for t in ("fail", "missing", "invalid", "write", "write")
        )
        observer = self.open_store()
        seen = []

        def fail(task, record):
            record("partial", [1])
            raise RuntimeError("provider unavailable")

        def write(task, record):
            seen.append(task["id"])
            record("draft", {"text": "α"})
            current = observer.get(task["id"])
            self.assertEqual(current["status"], "running")
            self.assertEqual(current["steps"][0]["result"], {"text": "α"})
            record("review", True)
            return {"body": ["α"]}

        run_one_poll(Worker(self.store, {"fail": fail, "invalid": lambda *_: object(), "write": write},
                            interval=3, batch_size=4))
        self.assertEqual(seen, [good])
        self.assertEqual(observer.get(later)["status"], "queued")
        for id, diagnostic in [(failed, "RuntimeError: provider unavailable"),
                               (unknown, "missing"), (invalid, "TypeError")]:
            task = observer.get(id)
            self.assertEqual(task["status"], "failed")
            self.assertIn(diagnostic, task["error"])
            self.assertIsNone(task["result"])
        self.assertEqual(observer.get(failed)["steps"][0]["result"], [1])
        failure_events = [e for e in observer.list_events() if e["task_id"] == failed]
        self.assertEqual([(e["status"], e["step"]) for e in failure_events], [
            ("queued", None), ("running", None), ("running", "partial"), ("failed", None),
        ])
        self.assertNotIn("provider unavailable", str(failure_events))
        task = observer.get(good)
        self.assertEqual(task["status"], "completed")
        self.assertEqual(task["result"], {"body": ["α"]})
        self.assertEqual([step["name"] for step in task["steps"]], ["draft", "review"])

    def test_restart_marks_interrupted_failed_without_replaying(self):
        interrupted, queued = self.enqueue(), self.enqueue()
        self.assertEqual(self.store._claim()["id"], interrupted)
        self.store._step(interrupted, "draft", "saved")
        recovered = self.open_store()
        run_one_poll(Worker(recovered, {"write": lambda task, _: task["id"]}, 1, 5))
        old = recovered.get(interrupted)
        self.assertEqual(old["status"], "failed")
        self.assertIn("interrupted", old["error"])
        self.assertEqual(old["steps"][0]["result"], "saved")
        self.assertEqual(recovered.get(queued)["result"], queued)
        recovered._recover()
        events = recovered.list_events()
        self.assertEqual([(e["status"], e["step"]) for e in events if e["task_id"] == interrupted],
                         [("queued", None), ("running", None), ("running", "draft"), ("failed", None)])

    def test_event_failure_rolls_back_task_and_step_writes(self):
        task = self.enqueue()
        self.store._claim()
        before = self.store.list_events()
        self.store._db.execute("""
            CREATE TRIGGER reject_event BEFORE INSERT ON events
            BEGIN SELECT RAISE(ABORT, 'reject event'); END
        """)
        for write in (self.enqueue, lambda: self.store._step(task, "draft", "text"),
                      lambda: self.store._finish(task, result="done"), self.store._recover):
            with self.assertRaisesRegex(sqlite3.IntegrityError, "reject event"):
                write()
        observer = self.open_store()
        self.assertEqual(len(observer.list_tasks()), 1)
        detail = observer.get(task)
        self.assertEqual((detail["status"], detail["steps"], detail["result"]), ("running", [], None))
        self.assertEqual(observer.list_events(), before)

    def test_claim_is_atomic_across_connections(self):
        id = self.enqueue()
        stores = [self.store, self.open_store()]
        barrier = threading.Barrier(len(stores))

        def claim(store):
            barrier.wait(timeout=5)
            return store._claim()

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(claim, stores))
        self.assertEqual([task["id"] for task in results if task is not None], [id])

    def test_stop_does_not_claim_another_task(self):
        first, second = self.enqueue(), self.enqueue()
        worker = Worker(self.store, {"write": lambda *_: worker.stop()}, 60, 2)
        worker.run()
        self.assertEqual(self.store.get(first)["status"], "completed")
        self.assertEqual(self.store.get(second)["status"], "queued")

    def test_idle_wake_and_coalesced_followup_batch(self):
        idle, started, release = (threading.Event() for _ in range(3))
        seen = []

        def write(task, record):
            seen.append((task["id"], threading.current_thread()))
            if len(seen) == 1:
                started.set()
                if not release.wait(5):
                    raise TimeoutError("test did not release first task")

        worker = Worker(self.store, {"write": write}, interval=3600, batch_size=1)
        wait = worker._control.wait

        def signal_idle(timeout):
            idle.set()
            return wait(timeout)

        with patch.object(worker._control, "wait", side_effect=signal_idle):
            worker.start()
            try:
                self.assertTrue(idle.wait(5))
                idle.clear()
                first, second, later = (self.enqueue() for _ in range(3))
                self.assertTrue(worker.request_wake())
                self.assertTrue(started.wait(5))
                for _ in range(10):
                    self.assertTrue(worker.request_wake())
                release.set()
                self.assertTrue(idle.wait(5))
                self.assertEqual(seen, [(first, worker), (second, worker)])
                self.assertEqual(self.store.get(later)["status"], "queued")
            finally:
                worker.stop()
                release.set()
                worker.join(5)
        self.assertFalse(worker.is_alive())
        self.assertFalse(worker.request_wake())
