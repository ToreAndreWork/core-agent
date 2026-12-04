import io
import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from core_agent.llm import (
    CONTEXT_WINDOW, DEFAULT_ENDPOINT, DEFAULT_MAX_TOKENS, DEFAULT_MODEL, chat_client,
)
from core_agent.queue import Store, Worker
from jobs.content_creator import make_job


class ClientTests(unittest.TestCase):
    def setUp(self):
        patcher = patch("core_agent.llm.build_opener")
        self.opener = patcher.start().return_value
        self.addCleanup(patcher.stop)
        self.client = chat_client(api_key="test-only", allow_insecure_http=True)

    def respond(self, content, reason="stop", **fields):
        self.opener.open.return_value = io.BytesIO(json.dumps({
            "choices": [{"finish_reason": reason, "message": {"content": content, **fields}}],
            "debug_info": {"http_code": 200},
        }).encode())

    def test_proxy_contract(self):
        self.respond('{"queries":["beaches"]}', reasoning_content="Not step history")
        result = self.client("Return queries.", {"task": {"prompt": "Beaches"}})
        self.assertEqual(result, {"queries": ["beaches"]})
        request = self.opener.open.call_args.args[0]
        self.assertEqual(request.full_url, DEFAULT_ENDPOINT)
        self.assertEqual(request.get_header("X-api-key"), "test-only")
        self.assertIsNone(request.get_header("Authorization"))
        body = json.loads(request.data)
        self.assertEqual(body["model"], DEFAULT_MODEL)
        self.assertEqual(body["max_tokens"], DEFAULT_MAX_TOKENS)
        self.assertEqual((body["temperature"], body["top_p"], body["top_k"]), (1.0, 1.0, 0))
        self.assertNotIn("response_format", body)
        self.assertEqual([m["role"] for m in body["messages"]], ["system", "user"])
        self.assertTrue(all(isinstance(m["content"], str) for m in body["messages"]))
        self.assertIn("exactly one JSON object", body["messages"][0]["content"])

    def test_invalid_and_truncated_responses(self):
        for content, reason in [('hello', 'stop'), ('```json\n{}\n```', 'stop'),
                                ('[]', 'stop'), ('{"number":NaN}', 'stop'),
                                ('{"text":"\\ud800"}', 'stop'), ('{}', 'length'),
                                (None, 'stop')]:
            with self.subTest(content=content), self.assertRaisesRegex(RuntimeError, "Invalid JSON"):
                self.respond(content, reason)
                self.client("Only JSON", {})

    def test_context_budget_and_configuration(self):
        with self.assertRaisesRegex(ValueError, "LLM_API_KEY"):
            chat_client()
        for limit in (0, CONTEXT_WINDOW, 1.5):
            with self.assertRaises(ValueError):
                chat_client("https://proxy.example/proxy.php", api_key="test-only", max_tokens=limit)
        for text in ("x" * CONTEXT_WINDOW, "🌊" * (CONTEXT_WINDOW // 4)):
            with self.assertRaisesRegex(RuntimeError, "128k budget"):
                self.client("Only JSON", {"data": text})
        self.opener.open.assert_not_called()
        client = chat_client("http://127.0.0.1/proxy.php", api_key="test-only", max_tokens=100)
        self.respond("{}")
        client("Only JSON", {"data": "short"})
        self.assertEqual(json.loads(self.opener.open.call_args.args[0].data)["max_tokens"], 100)

    def test_provider_errors_do_not_leak_response_body(self):
        self.opener.open.side_effect = HTTPError(
            DEFAULT_ENDPOINT, 401, "private diagnostic", {}, io.BytesIO(b"private diagnostic"))
        with self.assertRaisesRegex(RuntimeError, "^LLM endpoint returned HTTP 401$"):
            self.client("Only JSON", {})

    def test_remote_http_requires_explicit_opt_in(self):
        with self.assertRaisesRegex(ValueError, "Use HTTPS"):
            chat_client(api_key="test-only")
        chat_client("https://proxy.example/proxy.php", api_key="test-only")
        chat_client("http://127.0.0.1/proxy.php", api_key="test-only")
        self.opener.open.assert_not_called()


class ProxyIntegrationTests(unittest.TestCase):
    def test_job_over_http_and_redirect_rejection(self):
        requests = []

        class Proxy(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                if self.path == "/redirect":
                    self.send_response(307)
                    self.send_header("Location", "/proxy.php")
                    self.end_headers()
                    return
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                requests.append((self.headers.get("X-API-Key"), body))
                context = json.loads(body["messages"][1]["content"])
                step = context["current_step"]
                result = {
                    "plan": {"queries": ["beaches"]},
                    "evaluate": {"location_id": "shell-cove", "image_id": None},
                    "write": {"captions": {"instagram": "Explore fictional Shell Cove.",
                                           "facebook": "Explore fictional Shell Cove."}},
                }[step]
                payload = json.dumps({"choices": [{"message": {"content": json.dumps(result)},
                                                    "finish_reason": "stop"}]}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        server = HTTPServer(("127.0.0.1", 0), Proxy)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        base = f"http://127.0.0.1:{server.server_port}"
        client = chat_client(base + "/proxy.php", api_key="test-only")
        store = Store(":memory:")
        self.addCleanup(store.close)
        task_id = store.enqueue("content-creator", "Public beaches", {}, None)
        job = make_job(client, Path(__file__).resolve().parents[1] / "data/locations.json")
        Worker(store, {"content-creator": job}, 1, 1)._execute(store._claim())
        task = store.get(task_id)
        self.assertEqual(task["status"], "completed", task["error"])
        self.assertEqual(len(task["result"]["posts"]), 2)
        self.assertEqual([s["name"] for s in task["steps"]], ["plan", "search", "evaluate", "write"])
        self.assertEqual(len(requests), 3)
        self.assertTrue(all(key == "test-only" for key, _ in requests))
        redirected = chat_client(base + "/redirect", api_key="test-only")
        with self.assertRaisesRegex(RuntimeError, "HTTP 307"):
            redirected("Only JSON", {})
        self.assertEqual(len(requests), 3)

    def test_bad_json_becomes_persisted_task_error(self):
        with patch("core_agent.llm.build_opener") as opener:
            opener.return_value.open.return_value = io.BytesIO(
                b'{"choices":[{"message":{"content":"not JSON"}}]}')
            store = Store(":memory:")
            self.addCleanup(store.close)
            task_id = store.enqueue("content-creator", "Beaches", {}, None)
            job = make_job(chat_client("http://127.0.0.1/proxy.php", api_key="test-only"),
                           Path(__file__).resolve().parents[1] / "data/locations.json")
            Worker(store, {"content-creator": job}, 1, 1)._execute(store._claim())
            self.assertEqual(store.get(task_id)["status"], "failed")
            self.assertIn("Invalid JSON response", store.get(task_id)["error"])
