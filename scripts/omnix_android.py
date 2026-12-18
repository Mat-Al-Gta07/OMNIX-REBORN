#!/usr/bin/env python3
"""OMNIX's local, opt-in Android entry point using OpenJarvis primitives.

No cloud, tools with access to private data, or training stack. Run from a
source checkout; the only pip dependencies are httpx and tzdata.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import socket
import subprocess
import sys
import threading
import time
import unicodedata
import uuid
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

os.environ["OPENJARVIS_RUNTIME_PROFILE"] = "android-lite"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from openjarvis.agents.simple import SimpleAgent
from openjarvis.agents._stubs import AgentContext, AgentResult
from openjarvis.core.types import Conversation, Message, Role, ToolResult
from openjarvis.engine.openai_compat_engines import LlamaCppEngine

MAX_BODY = 65536
MAX_MESSAGE = 6000


def clock_answer(question: str, now: datetime) -> str | None:
    """Answer only explicit local-clock questions; no model guesswork."""
    normalized = "".join(c for c in unicodedata.normalize("NFD", question.lower())
                         if unicodedata.category(c) != "Mn")
    normalized = re.sub(r"[^a-z0-9 ]+", " ", normalized)
    normalized = " ".join(normalized.split())
    normalized = re.sub(r"^(hey omnix|omnix|por favor) ", "", normalized)
    normalized = re.sub(r" por favor$", "", normalized)
    if normalized in {"que hora es", "decime la hora", "dime la hora",
                      "dame la hora", "hora actual", "que hora tenemos"}:
        return f"Son las {now:%H:%M}."
    if normalized in {"que dia es hoy", "que fecha es hoy", "cual es la fecha",
                      "decime la fecha", "dime la fecha", "fecha de hoy",
                      "que fecha es", "que dia es"}:
        days = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")
        return f"Hoy es {days[now.weekday()]}, {now:%d/%m/%Y}."
    return None


class OmnixAgent(SimpleAgent):
    """Keep the original OpenJarvis conversation agent and add a clock skill."""

    agent_id = "omnix_android"

    def __init__(self, *args, timezone=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.timezone = timezone

    def run(self, input, context=None, **kwargs):
        now = datetime.now(self.timezone).astimezone(self.timezone)
        if answer := clock_answer(input, now):
            return AgentResult(
                content=answer,
                tool_results=[ToolResult(tool_name="local_clock", content=answer)],
                turns=1,
            )
        # Provide the phone's actual date/time to the small language model too.
        # Preserve personalization and prior messages already sent by the APK.
        existing = list(context.conversation.messages) if context else []
        existing.insert(0, Message(
            role=Role.SYSTEM,
            content=(
                f"Fecha y hora local actual: {now:%Y-%m-%d %H:%M %z}. "
                "Respondé en español, de forma breve y útil. "
                "No afirmes tener acceso a mensajes, archivos o aplicaciones."
            ),
        ))
        context = AgentContext(conversation=Conversation(messages=existing))
        return super().run(input, context, **kwargs)


def parse_messages(data):
    if not isinstance(data, dict):
        raise ValueError("Se esperaba un objeto JSON.")
    if data.get("stream", False):
        raise ValueError("Este perfil admite únicamente stream=false.")
    messages = data.get("messages")
    if not isinstance(messages, list) or not messages or len(messages) > 32:
        raise ValueError("messages debe contener entre 1 y 32 mensajes.")
    parsed = []
    for item in messages:
        if (not isinstance(item, dict)
                or item.get("role") not in ("system", "user", "assistant")
                or not isinstance(item.get("content"), str)
                or len(item["content"]) > MAX_MESSAGE):
            raise ValueError("Mensaje de texto o rol inválido.")
        parsed.append(Message(role=Role(item["role"]), content=item["content"]))
    if parsed[-1].role != Role.USER or not parsed[-1].text.strip():
        raise ValueError("El último mensaje debe ser del usuario.")
    if not any(m.role == Role.SYSTEM for m in parsed):
        parsed.insert(0, Message(role=Role.SYSTEM, content="Tu nombre es OMNIX."))
    max_tokens = data.get("max_tokens", 256)
    temp = data.get("temperature", 0.6)
    if type(max_tokens) is not int or max_tokens < 1:
        raise ValueError("max_tokens inválido.")
    if type(temp) not in (int, float) or not math.isfinite(temp) or not 0 <= temp <= 2:
        raise ValueError("temperature inválida.")
    return parsed[:-1], parsed[-1].text, min(max_tokens, 256), float(temp)


class LocalServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr, engine, timezone=None):
        super().__init__(addr, Handler)
        self.engine = engine
        self.timezone = timezone
        self.inference_lock = threading.Lock()


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(15)

    def log_message(self, format, *args):
        # Don't log prompts, payloads or user content.
        pass

    def send_json(self, code, data):
        raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def error(self, code, message):
        self.send_json(code, {"error": {"message": message, "type": "omnix_error"}})

    def allowed(self):
        port = self.server.server_port
        # Native app calls and CLI only; no browser cross-origin access.
        if self.headers.get("Host") not in (f"127.0.0.1:{port}", f"localhost:{port}"):
            self.error(403, "Host no permitido.")
            return False
        if self.headers.get("Origin"):
            self.error(403, "Origen web no permitido.")
            return False
        return True

    def do_GET(self):
        if not self.allowed():
            return
        if self.path == "/health":
            self.send_json(200, {"status": "ok", "runtime": "openjarvis-android-lite",
                                 "engine": "llamacpp", "agent": "omnix_android"})
        elif self.path == "/v1/models":
            try:
                models = self.server.engine.list_models()
                if not models:
                    return self.error(503, "Motor llama.cpp no disponible.")
                self.send_json(200, {"object": "list", "data": [
                    {"id": m, "object": "model", "owned_by": "local"} for m in models
                ]})
            except Exception:
                self.error(503, "Motor llama.cpp no disponible.")
        else:
            self.error(404, "Ruta no disponible.")

    def do_POST(self):
        if not self.allowed():
            return
        if self.path != "/v1/chat/completions":
            return self.error(404, "Ruta no disponible.")
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= MAX_BODY:
                return self.error(413, "Tamaño de solicitud inválido.")
            data = json.loads(self.rfile.read(length))
            history, question, max_tokens, temperature = parse_messages(data)
        except (ValueError, TypeError, OSError):
            return self.error(400, "Solicitud inválida: se requieren mensajes de texto.")
        if not self.server.inference_lock.acquire(blocking=False):
            return self.error(429, "OMNIX está procesando otra consulta. Reintentá.")
        try:
            engine = self.server.engine
            # Resolve the loaded model from the trusted local backend.
            models = engine.list_models()
            if not models:
                return self.error(503, "Motor llama.cpp no disponible.")
            requested = data.get("model")
            model = requested if requested in models else models[0]
            agent = OmnixAgent(engine, model, temperature=temperature,
                               max_tokens=max_tokens, timezone=self.server.timezone)
            result = agent.run(question, AgentContext(
                conversation=Conversation(messages=history)))
            answer = agent._strip_think_tags(result.content)
            if not answer:
                return self.error(502, "El modelo devolvió una respuesta vacía.")
            self.send_json(200, {
                "id": "chatcmpl-" + uuid.uuid4().hex,
                "object": "chat.completion",
                "created": int(time.time()),
                "model": model,
                "choices": [{"index": 0, "message": {"role": "assistant", "content": answer},
                             "finish_reason": "stop"}],
            })
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception:
            self.error(502, "Error del motor local o tiempo de espera agotado.")
        finally:
            self.server.inference_lock.release()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--engine-port", type=int, default=8081)
    parser.add_argument("--timezone", default=None)
    parser.add_argument("--launch", action="store_true",
                        help="Start and manage the existing llama-server binary too.")
    parser.add_argument("--llama-bin", type=Path,
                        default=Path.home() / "llama.cpp/build/bin/llama-server")
    parser.add_argument("--model", type=Path, default=Path.home() / "llama.cpp/models/qwen.gguf")
    parser.add_argument("--ctx", type=int, default=1024)
    parser.add_argument("--threads", type=int, default=4)
    args = parser.parse_args()
    if (not 1024 <= args.port <= 65535 or not 1024 <= args.engine_port <= 65535
            or args.port == args.engine_port or args.ctx < 512 or not 1 <= args.threads <= 16):
        parser.error("Puertos, tamaño de contexto o hilos inválidos.")
    try:
        timezone = ZoneInfo(args.timezone) if args.timezone else None
    except ZoneInfoNotFoundError:
        parser.error("Zona horaria no encontrada; instalá tzdata.")
    # Don't allow environment proxy settings to route requests away from localhost.
    engine = LlamaCppEngine(host=f"http://127.0.0.1:{args.engine_port}",
                            timeout=90, trust_env=False)
    child = None
    server = None
    try:
        server = LocalServer(("127.0.0.1", args.port), engine, timezone)
        if args.launch:
            if not args.llama_bin.is_file() or not args.model.is_file():
                parser.error("No se encontró llama-server o qwen.gguf; revisá sus rutas.")
            # Don't attach to an unintended process occupying the backend port.
            with socket.socket() as probe:
                probe.bind(("127.0.0.1", args.engine_port))
            child = subprocess.Popen([
                str(args.llama_bin), "-m", str(args.model),
                "--host", "127.0.0.1", "--port", str(args.engine_port),
                "-c", str(args.ctx), "-t", str(args.threads), "-np", "1",
            ])
            print("Esperando al motor local...", flush=True)
            deadline = time.monotonic() + 180
            while not engine.health():
                if child.poll() is not None or time.monotonic() >= deadline:
                    raise RuntimeError("llama-server no pudo iniciar.")
                time.sleep(1)
        elif not engine.health():
            raise RuntimeError("Iniciá llama-server en el puerto del motor o usá --launch.")
        print(f"OMNIX listo en http://127.0.0.1:{args.port} (OpenJarvis Android Lite).",
              flush=True)
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nOMNIX detenido.")
    except (OSError, RuntimeError) as exc:
        print(f"No se pudo iniciar OMNIX: {exc}", file=sys.stderr)
        return 1
    finally:
        if server:
            server.server_close()
        engine.close()
        if child and child.poll() is None:
            child.terminate()
            try:
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
