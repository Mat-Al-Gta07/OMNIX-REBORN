"""Local HTTP integration test with the real OpenJarvis agent and engine adapter."""
import importlib.util
import json
import threading
import unittest
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, build_opener, ProxyHandler
from zoneinfo import ZoneInfo

path = Path(__file__).resolve().with_name("omnix_android.py")
spec = importlib.util.spec_from_file_location("omnix_android", path)
app = importlib.util.module_from_spec(spec)
spec.loader.exec_module(app)


class MockLlama(BaseHTTPRequestHandler):
    calls = []

    def log_message(self, *args):
        pass

    def respond(self, code, body):
        raw = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        self.respond(200, {"data": [{"id": "qwen.gguf"}]})

    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.calls.append(payload)
        self.respond(200, {"choices": [{"message": {"content": "La Luna es un satélite."},
                                       "finish_reason": "stop"}], "usage": {}})


class AndroidTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.backend = ThreadingHTTPServer(("127.0.0.1", 0), MockLlama)
        cls.engine = app.LlamaCppEngine(host=f"http://127.0.0.1:{cls.backend.server_port}",
                                        trust_env=False)
        cls.front = app.LocalServer(("127.0.0.1", 0), cls.engine,
                                    ZoneInfo("America/Argentina/Buenos_Aires"))
        for server in (cls.backend, cls.front):
            threading.Thread(target=server.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.front.server_port}"

    @classmethod
    def tearDownClass(cls):
        for server in (cls.front, cls.backend):
            server.shutdown()
            server.server_close()
        cls.engine.close()

    def api(self, route, data=None, headers=None):
        request = Request(self.base + route,
                          data=json.dumps(data).encode() if data is not None else None,
                          headers=headers or {})
        with build_opener(ProxyHandler({})).open(request, timeout=5) as response:
            return json.load(response)

    def chat(self, question):
        return self.api("/v1/chat/completions", {
            "model": "qwen.gguf",
            "messages": [{"role": "system", "content": "Tu nombre es Nova."},
                         {"role": "user", "content": "¿Qué es un satélite?"},
                         {"role": "assistant", "content": "Un cuerpo que orbita."},
                         {"role": "user", "content": question}],
            "stream": False, "max_tokens": 256, "temperature": 0.6,
        })

    def test_models_and_health(self):
        self.assertEqual(self.api("/health")["runtime"], "openjarvis-android-lite")
        self.assertEqual(self.api("/v1/models")["data"][0]["id"], "qwen.gguf")

    def test_real_agent_calls_engine_with_history(self):
        result = self.chat("¿Qué es la Luna?")
        self.assertEqual(result["choices"][0]["message"]["content"], "La Luna es un satélite.")
        payload = MockLlama.calls[-1]
        self.assertIn("Tu nombre es Nova.", payload["messages"][0]["content"])
        self.assertIn("Fecha y hora local actual:", payload["messages"][0]["content"])
        self.assertEqual([m["role"] for m in payload["messages"]],
                         ["system", "user", "assistant", "user"])
        self.assertEqual(payload["messages"][-1]["content"], "¿Qué es la Luna?")
        self.assertEqual(payload["max_tokens"], 256)

    def test_clock_without_generation(self):
        count = len(MockLlama.calls)
        result = self.chat("Hey OMNIX, ¿qué hora es?")
        self.assertRegex(result["choices"][0]["message"]["content"], r"Son las \d\d:\d\d\.")
        self.assertEqual(len(MockLlama.calls), count)
        now = datetime(2026, 12, 17, 21, 30)
        self.assertEqual(app.clock_answer("¿qué día es hoy?", now), "Hoy es jueves, 17/12/2026.")
        self.assertIsNone(app.clock_answer("¿Qué hora es en Japón?", now))

    def test_invalid_body_and_origin(self):
        with self.assertRaises(HTTPError) as error:
            self.api("/v1/chat/completions", {"messages": []})
        self.assertEqual(error.exception.code, 400)
        with self.assertRaises(HTTPError) as error:
            self.api("/v1/models", headers={"Origin": "https://example.org"})
        self.assertEqual(error.exception.code, 403)

    def test_invalid_stream_rejected(self):
        with self.assertRaises(HTTPError) as error:
            self.api("/v1/chat/completions", {"stream": True, "messages": [
                {"role": "user", "content": "holaaa"}]})
        self.assertEqual(error.exception.code, 400)


if __name__ == "__main__":
    unittest.main()
