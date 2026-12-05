import io
import json
import unittest
from unittest.mock import Mock

from core_agent.api import application
from core_agent.queue import Store


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.store = Mock()
        self.worker = Mock()
        self.worker.is_alive.return_value = True
        self.token = "local-test"
        self.app = application(self.store, {"content-creator": lambda params: None},
                               self.token, self.worker)

    def request(self, method, path, body=b"", authenticated=True, query=""):
        env = {"REQUEST_METHOD": method, "PATH_INFO": path, "QUERY_STRING": query,
               "CONTENT_TYPE": "application/json", "CONTENT_LENGTH": str(len(body)),
               "wsgi.input": io.BytesIO(body)}
        if authenticated:
            env["HTTP_AUTHORIZATION"] = "Bearer " + self.token
        response = Mock()
        result = json.loads(b"".join(self.app(env, response)))
        return int(response.call_args.args[0][:3]), result

    def test_only_health_is_public(self):
        self.assertEqual(self.request("GET", "/health", authenticated=False)[0], 200)
        self.assertEqual(self.request("GET", "/tasks", authenticated=False)[0], 401)
        self.assertEqual(self.request("GET", "/events", authenticated=False)[0], 401)

    def test_worker_wake(self):
        self.assertEqual(self.request("POST", "/worker/wake", authenticated=False)[0], 401)
        self.assertEqual(self.request("GET", "/worker/wake")[0], 404)
        self.worker.request_wake.assert_not_called()
        self.worker.request_wake.return_value = True
        self.assertEqual(self.request("POST", "/worker/wake"), (202, {"status": "requested"}))
        self.worker.request_wake.assert_called_once_with()
        self.worker.request_wake.return_value = False
        self.assertEqual(self.request("POST", "/worker/wake")[0], 503)
        self.assertEqual(self.store.mock_calls, [])

    def test_event_feed_snapshot_and_cursor(self):
        store = Store(":memory:")
        self.addCleanup(store.close)
        self.app = application(store, {}, self.token, self.worker)
        self.assertEqual(self.request("GET", "/events"), (200, {"events": []}))
        task = store.enqueue("write", "private prompt", {"private": True}, "private data")
        store._claim()
        store._step(task, "draft", "private draft")
        store._finish(task, result="private result")
        code, body = self.request("GET", "/events")
        self.assertEqual(code, 200)
        events = body["events"]
        self.assertEqual([(e["status"], e["step"]) for e in events], [
            ("queued", None), ("running", None), ("running", "draft"), ("completed", None),
        ])
        ids = [e["id"] for e in events]
        self.assertEqual(ids, sorted(set(ids)))
        for event in events:
            self.assertEqual(set(event), {"id", "task_id", "job_type", "status", "step", "created_at"})
            self.assertEqual((event["task_id"], event["job_type"]), (task, "write"))
            self.assertTrue(event["created_at"])
        for query, page in [("limit=2", events[-2:]), ("after=0&limit=2", events[:2]),
                            (f"after={ids[0]}&limit=2", events[1:3]), (f"after={ids[-1]}", [])]:
            with self.subTest(query=query):
                self.assertEqual(self.request("GET", "/events", query=query), (200, {"events": page}))

    def test_invalid_event_pagination(self):
        for query in ("after=-1", "after=", "after=x", f"after={2**63}", "limit=0", "limit=101"):
            with self.subTest(query=query):
                self.assertEqual(self.request("GET", "/events", query=query)[0], 400)
        self.store.list_events.assert_not_called()

    def test_submit_with_data_and_defaults(self):
        self.store.enqueue.return_value = 7
        response = self.request("POST", "/tasks", json.dumps({
            "job_type": "content-creator", "prompt": "Public beaches", "data": ["summer"],
        }).encode())
        self.assertEqual(response, (202, {"id": 7}))
        self.store.enqueue.assert_called_once_with("content-creator", "Public beaches", {}, ["summer"])

    def test_bad_requests_do_not_enqueue(self):
        for body in (b"{", b'{"job_type":"other","prompt":"hi"}',
                     b'{"job_type":"content-creator","prompt":"\\ud800"}',
                     b'{"job_type":"content-creator","prompt":"ok","data":NaN}'):
            self.assertEqual(self.request("POST", "/tasks", body)[0], 400)
        self.store.enqueue.assert_not_called()

    def test_filtered_history_and_detail(self):
        self.store.list_tasks.return_value = [{"id": 7}]
        response = self.request("GET", "/tasks", query="job_type=content-creator&status=completed")
        self.assertEqual(response, (200, {"tasks": [{"id": 7}]}))
        self.store.list_tasks.assert_called_once_with(job_type="content-creator", status="completed",
                                                      limit=50, offset=0)
        self.store.get.return_value = {"id": 7, "steps": [], "result": None}
        self.assertEqual(self.request("GET", "/tasks/7"), (200, self.store.get.return_value))
        self.store.get.return_value = None
        self.assertEqual(self.request("GET", "/tasks/7")[0], 404)
