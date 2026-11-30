"""Serve fixed demo assets and a local JSON API."""

from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from urllib.parse import urlsplit

from .models import InputError
from .session import SessionStore
from .live import LiveCapture, LiveSourceError


ROOT = Path(__file__).resolve().parent.parent
MAX_BODY = 262_144
EXAMPLES = {
    "questions": "questions.json",
    "conflict": "conflict.json",
    "compliance": "compliance.json",
}
ASSETS = {
    "/": ("web/index.html", "text/html; charset=utf-8"),
    "/app.js": ("web/app.js", "text/javascript; charset=utf-8"),
    "/styles.css": ("web/styles.css", "text/css; charset=utf-8"),
}
ASSETS.update({f"/api/examples/{key}": (f"examples/{filename}", "application/json; charset=utf-8")
               for key, filename in EXAMPLES.items()})


class Handler(BaseHTTPRequestHandler):
    def __init__(self, *args, agent, **kwargs):
        self.agent = agent
        self.sessions = kwargs.pop("sessions", SessionStore())
        self.live = kwargs.pop("live", LiveCapture())
        super().__init__(*args, **kwargs)

    def setup(self):
        self.timeout = 15
        super().setup()

    def send_bytes(self, status, content_type, body):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, status, data):
        self.send_bytes(status, "application/json; charset=utf-8",
                        json.dumps(data, ensure_ascii=False).encode("utf-8"))

    def do_GET(self):
        route = urlsplit(self.path).path
        if route == "/health":
            self.send_json(200, {
                "状态": "就绪",
                "模型已配置": self.agent.model is not None,
                "活跃会话数": self.sessions.active_count(),
            })
        elif route.startswith("/api/live/status/"):
            session_id = route.rsplit("/", 1)[-1]
            try:
                self.sessions.validate_id(session_id)
                self.send_json(200, self.live.status(session_id))
            except ValueError as exc:
                self.send_json(400, {"错误": str(exc)})
        elif route.startswith("/api/sessions/"):
            parts = route.split("/")
            if len(parts) == 5 and parts[4] == "report":
                session_id = parts[3]
                try:
                    self.send_json(200, self.sessions.report(session_id))
                except (KeyError, ValueError) as exc:
                    self.send_json(404 if isinstance(exc, KeyError) else 400,
                                   {"错误": str(exc) if isinstance(exc, ValueError) else "会话不存在"})
            elif len(parts) == 4:
                session_id = parts[3]
                try:
                    self.send_json(200, self.sessions.summary(session_id))
                except (KeyError, ValueError) as exc:
                    self.send_json(404 if isinstance(exc, KeyError) else 400,
                                   {"错误": str(exc) if isinstance(exc, ValueError) else "会话不存在"})
            else:
                self.send_json(404, {"错误": "路由不存在"})
        elif route in ASSETS:
            filename, content_type = ASSETS[route]
            self.send_bytes(200, content_type, (ROOT / filename).read_bytes())
        else:
            self.send_json(404, {"错误": "路由不存在"})

    def do_POST(self):
        route = urlsplit(self.path).path
        if route not in (
            "/api/decide",
            "/api/live/connect",
            "/api/live/disconnect",
            "/api/live/capture",
            "/api/live/ingest",
        ):
            self.send_json(404, {"错误": "路由不存在"})
            return
        if self.headers.get_content_type() != "application/json":
            self.send_json(415, {"错误": "Content-Type 必须为 application/json"})
            return
        try:
            length = int(self.headers.get("Content-Length", "-1"))
        except ValueError:
            length = -1
        if length < 0:
            self.send_json(411, {"错误": "需要合法的 Content-Length"})
            return
        if length > MAX_BODY:
            self.send_json(413, {"错误": f"请求体不能超过 {MAX_BODY} 字节"})
            return
        try:
            data = json.loads(self.rfile.read(length).decode("utf-8-sig"))
        except (UnicodeDecodeError, ValueError, RecursionError) as exc:
            error = str(exc) if isinstance(exc, InputError) else "请求体必须是有效的 UTF-8 JSON"
            self.send_json(400, {"错误": error})
            return

        if route == "/api/live/connect":
            try:
                session_id = self.sessions.validate_id(data.get("会话ID", ""))
                status = self.live.connect(session_id, data)
                self.send_json(200, status)
            except (AttributeError, ValueError, LiveSourceError) as exc:
                self.send_json(400, {"错误": str(exc)})
            return
        if route == "/api/live/disconnect":
            try:
                session_id = self.sessions.validate_id(data.get("会话ID", ""))
                self.send_json(200, self.live.disconnect(session_id))
            except ValueError as exc:
                self.send_json(400, {"错误": str(exc)})
            return
        if route in ("/api/live/capture", "/api/live/ingest"):
            try:
                session_id = self.sessions.validate_id(data.get("会话ID", ""))
                snapshot = self.live.capture(session_id) if route == "/api/live/capture" else data
                snapshot["会话ID"] = session_id
                result = self.agent.decide(snapshot)
                result["会话摘要"] = self.sessions.record(session_id, snapshot, result)
                self.send_json(200, result)
            except (KeyError, ValueError, LiveSourceError, RecursionError) as exc:
                status = 404 if isinstance(exc, KeyError) else 400
                self.send_json(status, {"错误": str(exc)})
            return

        try:
            result = self.agent.decide(data)
            session_id = data.get("会话ID") if isinstance(data, dict) else None
            if session_id is not None:
                result["会话摘要"] = self.sessions.record(session_id, data, result)
        except (InputError, ValueError, RecursionError) as exc:
            self.send_json(400, {"错误": str(exc)})
            return
        self.send_json(200, result)


def run(agent, host, port):
    sessions = SessionStore()
    live = LiveCapture()
    with ThreadingHTTPServer((host, port), partial(Handler, agent=agent, sessions=sessions, live=live)) as server:
        address, bound_port = server.server_address
        print(f"ContentAgent → http://{address}:{bound_port}", flush=True)
        server.serve_forever()
