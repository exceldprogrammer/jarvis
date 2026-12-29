import json, os, sys, tempfile, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import pytest

os.environ.setdefault("JARVIS_HOME", tempfile.mkdtemp())
sys.path.insert(0, str(Path(__file__).parents[1]))
from jarvis import config
from jarvis.__main__ import Jarvis


class UI:
    def __init__(self): self.said, self.asked, self.yes = [], [], True
    def say(self, t): self.said.append(t)
    speak_first = trouble = say
    def status(self, t): pass
    def confirm(self, q, d=""): self.asked.append((q, d)); return self.yes


class FakeOllama:
    """Speaks Ollama's /api/chat protocol and plays back scripted replies."""
    def __init__(self):
        self.script, self.requests = [], []
        me = self
        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_POST(self):
                req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                me.requests.append(req)
                r = me.script.pop(0)
                self.send_response(200); self.end_headers()
                msg = {"role": "assistant", "content": ""}
                if isinstance(r, str):
                    if req.get("stream"):
                        for i in range(0, len(r), 7):
                            self.wfile.write(json.dumps({"model": "m", "message": {**msg, "content": r[i:i+7]}, "done": False}).encode() + b"\n")
                    else: msg["content"] = r
                else:
                    msg["tool_calls"] = [{"function": {"name": n, "arguments": a}} for n, a in r]
                self.wfile.write(json.dumps({"model": "m", "message": msg, "done": True}).encode() + b"\n")
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"


@pytest.fixture
def llm():
    f = FakeOllama(); yield f; f.server.shutdown()


@pytest.fixture
def j(llm):
    for n in ("facts", "history", "reminders", "skills", "watches", "companion"): (config.HOME / f"{n}.json").unlink(missing_ok=True)
    return Jarvis(config.Config(ollama_host=llm.url, your_name="Sam"), UI())
