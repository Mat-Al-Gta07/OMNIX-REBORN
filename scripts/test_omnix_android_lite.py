"""Local HTTP integration test with the real OpenJarvis agent and engine adapter."""
import importlib.util
import json
import threading
import unittest
from unittest.mock import patch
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

    def test_web_search_is_explicit_and_disabled_by_default(self):
        self.assertIsNone(app.web_query("¿Qué es la Luna?"))
        self.assertEqual(app.web_query("Hey OMNIX, buscá en internet la Luna"), "la Luna")
        self.assertEqual(app.web_query("buscá en internet"), "")
        self.assertFalse(self.api("/health")["web_search"])
        with patch.object(app, "search_web") as search:
            response = self.chat("Buscá en internet la Luna")
            self.assertIn("desactivada", response["choices"][0]["message"]["content"])
            search.assert_not_called()

    def test_web_search_separates_history_and_handles_failure(self):
        self.front.web_search = True
        self.addCleanup(setattr, self.front, "web_search", False)
        entries = [{"title": "La Luna", "snippet": "Satélite de la Tierra.",
                    "url": "https://example.org/luna"}]
        with patch.object(app, "search_web", return_value=entries) as search:
            result = self.chat("Buscá en internet la Luna")
            search.assert_called_once_with("la Luna")
            answer = result["choices"][0]["message"]["content"]
            self.assertIn("https://example.org/luna", answer)
            self.assertIn("La Luna es un satélite.", answer)
            payload = MockLlama.calls[-1]
            self.assertEqual([m["role"] for m in payload["messages"]], ["system", "user"])
            self.assertNotIn("Un cuerpo que orbita.", str(payload))
            self.assertIn("Satélite de la Tierra.", str(payload))
            self.assertEqual(payload["max_tokens"], 96)
        with patch.object(app, "search_web", side_effect=app.httpx.ConnectError("offline")):
            count = len(MockLlama.calls)
            answer = self.chat("Buscá en internet la Luna")["choices"][0]["message"]["content"]
            self.assertIn("No pude consultar internet", answer)
            self.assertEqual(count, len(MockLlama.calls))
        with patch.object(app, "search_web") as search:
            answer = self.chat("Buscá en internet mis contactos")["choices"][0]["message"]["content"]
            self.assertIn("datos personales", answer)
            search.assert_not_called()

    def test_search_provider_strict_params_and_result_parsing(self):
        fixture = """<a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.org%2Fluna">La <b>Luna</b></a>
        <a class="result__snippet">Satélite de la Tierra.</a>
        <a class="result__a" href="javascript:alert(1)">Malo</a><a class="result__snippet">No usar</a>
        <a class="result__a" href="https://example.net/space">Espacio</a><div class="result__snippet">Astronomía.</div>"""
        client = app.httpx.Client
        def fake(request):
            self.assertEqual(request.url.host, "html.duckduckgo.com")
            self.assertEqual(request.url.params["kp"], "1")
            self.assertNotIn("!", request.url.params["q"])
            return app.httpx.Response(200, headers={"Content-Type": "text/html; charset=utf-8"}, text=fixture)
        with patch.object(app.httpx, "Client", side_effect=lambda **kw: client(transport=app.httpx.MockTransport(fake), **kw)):
            results = app.search_web("!g la Luna")
        self.assertEqual(len(results), 2)
        self.assertEqual(results[0], {"title": "La Luna", "url": "https://example.org/luna", "snippet": "Satélite de la Tierra."})
        self.assertEqual(results[1]["title"], "Espacio")
        self.assertIsNone(app.public_result_url("http://127.0.0.1:8080/"))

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
