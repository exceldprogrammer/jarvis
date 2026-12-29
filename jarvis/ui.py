"""The window: a small web page served only to this computer, opened as its own window."""
import json
import os
import queue
import secrets
import shutil
import subprocess
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .config import HOME, write_json

PAGE = Path(__file__).with_name("window.html")


class Window:
    def __init__(self, hub, actions):
        """actions(name, value) handles a click and returns something to send back."""
        self.token = secrets.token_urlsafe(24)
        window = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def allowed(self):
                # The secret address keeps other programs and websites out; the Host check stops name tricks.
                given = self.headers.get("X-Token") or self.path.partition("?t=")[2]
                return (self.headers.get("Host") == f"127.0.0.1:{window.port}" and self.headers.get("Origin") in (None, f"http://127.0.0.1:{window.port}")
                        and secrets.compare_digest(given.encode(), window.token.encode()))

            def answer(self, code, body=b"", kind="application/json"):
                self.send_response(code)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Security-Policy", "default-src 'self' 'unsafe-inline'; img-src data:; frame-ancestors 'none'")
                self.send_header("Referrer-Policy", "no-referrer")
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if not self.allowed():
                    return self.answer(403)
                path = self.path.partition("?")[0]
                if path == "/":
                    return self.answer(200, PAGE.read_bytes(), "text/html; charset=utf-8")
                if path != "/events":
                    return self.answer(404)
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                q = hub.view()
                try:
                    while True:
                        try:
                            self.wfile.write(f"data: {json.dumps(q.get(timeout=15))}\n\n".encode())
                        except queue.Empty:
                            self.wfile.write(b": still here\n\n")
                        self.wfile.flush()
                except OSError:
                    pass
                finally:
                    hub.leave(q)

            def do_POST(self):
                if not self.allowed():
                    return self.answer(403)
                try:
                    data = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length", 0)), 20000)))
                    result = actions(str(data["do"]), data.get("value"))
                except (ValueError, KeyError, TypeError) as e:
                    return self.answer(400, json.dumps({"error": str(e)}).encode())
                self.answer(200, json.dumps(result).encode())

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.port = self.server.server_port
        self.url = f"http://127.0.0.1:{self.port}/?t={self.token}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        write_json(HOME / "window.json", {"url": self.url})


def open_window(url: str) -> None:
    """Edge and Chrome can show a page as a plain window without tabs. Edge comes with Windows."""
    roots = [os.environ.get(k, "") for k in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")]
    places = [Path(r) / p for r in roots if r for p in ("Microsoft/Edge/Application/msedge.exe", "Google/Chrome/Application/chrome.exe")]
    if sys.platform == "darwin":
        places = [Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"), Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge")]
    browser = next((str(p) for p in places if p.exists()), None) or shutil.which("google-chrome") or shutil.which("chromium")
    if browser:
        subprocess.Popen([browser, f"--app={url}", "--window-size=900,940"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        webbrowser.open(url)
