import subprocess, sys, threading, time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace as NS
import pytest
from jarvis import watch, config
from jarvis.watch import FolderScan

texts = lambda w: [n["text"] for n in w.notices]

@pytest.fixture
def w(j, monkeypatch, tmp_path):
    monkeypatch.setattr(Path, "home", lambda: tmp_path); (tmp_path / "Downloads").mkdir()
    x = watch.Watcher(config.Config(quiet_from_hour=0, quiet_to_hour=0)); j.watcher = x; return x

def battery(monkeypatch, percent, plugged=False):
    monkeypatch.setattr(watch.psutil, "sensors_battery", lambda: percent and NS(percent=percent, power_plugged=plugged), raising=False)

def test_battery_warns_once_per_level(w, monkeypatch):
    for p in (50, 20, 19, 10, 9): battery(monkeypatch, p); w.check_battery()
    assert len(w.notices) == 2 and [n["urgent"] for n in w.notices] == [False, True]
    battery(monkeypatch, 30, True); w.check_battery(); battery(monkeypatch, 15); w.check_battery(); assert len(w.notices) == 3
    battery(monkeypatch, None); w.check_battery()

def test_disk_and_memory(w, monkeypatch):
    monkeypatch.setattr(watch.shutil, "disk_usage", lambda p: NS(free=3e9, total=500e9))
    w.check_disk(); w.check_disk(); assert len(w.notices) == 1 and "3 gigabytes" in texts(w)[0]
    monkeypatch.setattr(watch.psutil, "virtual_memory", lambda: NS(percent=97))
    for _ in range(5): w.check_memory()
    assert len(w.notices) == 2 and "out of memory" in texts(w)[1]

def test_downloads_only_when_finished(w, tmp_path):
    d = tmp_path / "Downloads"; part = d / "film.mp4.crdownload"; part.write_text("x")
    w.check_downloads(); w.check_downloads(); assert not w.notices
    part.rename(d / "film.mp4"); w.check_downloads(); assert not w.notices
    w.check_downloads(); w.check_downloads(); assert texts(w) == ["Your download has finished: film.mp4."] and w.notices[0]["outside"]
    (d / "film.mp4").rename(d / "renamed.mp4"); w.check_downloads(); w.check_downloads(); assert len(w.notices) == 1

def test_quiet_hours_hold_but_urgent_passes(w):
    w.quiet_until = time.time() + 60; w.tell("later"); w.tell("now", urgent=True)
    assert [n["text"] for n in w.ready()] == ["now"]; w.quiet_until = 0
    assert [n["text"] for n in w.ready()] == ["later"] and w.ready() == []

@pytest.mark.parametrize("start,end,hour,quiet", [(23, 7, 2, True), (23, 7, 12, False), (13, 15, 14, True), (0, 0, 5, False)])
def test_quiet_clock(w, monkeypatch, start, end, hour, quiet):
    monkeypatch.setattr(watch, "datetime", NS(now=lambda: NS(hour=hour))); w.cfg.quiet_from_hour, w.cfg.quiet_to_hour = start, end
    assert w.quiet_now() is quiet

def test_break(w, monkeypatch):
    pos = [0, 0]; monkeypatch.setitem(sys.modules, "pyautogui", NS(position=lambda: tuple(pos)))
    w.check_break(); assert not w.notices
    w.session_start -= 7300; pos[0] = 5; w.check_break(); assert "break" in texts(w)[0]
    w.session_start -= 7300; w.last_move -= 900; pos[0] = 9; w.check_break(); assert len(w.notices) == 1

def test_website_words_and_change(j, w):
    body = ["Tickets: sold out"]
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def do_GET(self): self.send_response(200); self.end_headers(); self.wfile.write(f"<script>{time.time()}</script><p>{body[0]}</p>".encode())
    s = HTTPServer(("127.0.0.1", 0), H); threading.Thread(target=s.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{s.server_port}"
    call = lambda n, **a: j.tools.call(n, a, False)[0]
    assert call("watch_for", kind="website", target=url, text="On Sale").startswith("Watching"); call("watch_for", kind="website", target=url)
    def go(): w.next_run = {k: v for k, v in w.next_run.items() if isinstance(k, str)}; w.step()
    w.next_run = {n: 9e12 for n, *_ in w.ALWAYS}
    go(); go(); assert not w.notices and len(w.watches) == 2
    body[0] = "Tickets: ON SALE now"; go(); assert len(w.notices) == 2 and w.watches == []
    call("watch_for", kind="website", target=url); s.shutdown(); s.server_close()
    for _ in range(7): go()
    assert len(w.notices) == 3 and "keep trying" in texts(w)[2]
    assert len(watch.Watcher(w.cfg).watches) == 1  # survives a restart
    assert "Stopped" in call("stop_watching", text="all") and "no special watches" in call("status_report")

def test_news_app_and_folder(j, w, monkeypatch, tmp_path):
    news = [{"title": "Old", "url": "1"}]; monkeypatch.setattr(watch, "headlines", lambda t: list(news))
    a = {"kind": "news", "target": "Mars", "text": "", "state": None}
    w.check_watch(a); assert not w.notices
    news.insert(0, {"title": "Landing", "url": "2"}); w.check_watch(a); w.check_watch(a); assert texts(w) == ["News about Mars: Landing."]
    p = subprocess.Popen(["sleep", "30"]); assert w.add("app", "sleep").startswith("Watching"); b = w.watches[-1]
    assert not w.check_watch(b); p.kill(); p.wait()
    assert w.check_watch(b) and "sleep has closed" in texts(w)[1]
    for bad in (("app", "nosuchapp"), ("folder", "/nope"), ("website", "file:///etc/passwd"), ("cat", "x"), ("news", " ")):
        with pytest.raises(watch.WatchError): w.add(*bad)
    assert j.tools.call("watch_for", {"kind": "folder", "target": "/etc"}, False)[0].startswith("Error")

def test_speaks_first_and_can_discuss_it(j, w, llm):
    w.tell("News about Mars: Landing.", outside=True)
    assert j.speak_up() and not j.speak_up() and j.ui.said == ["News about Mars: Landing."]
    llm.script = ["They landed."]; j.answer("tell me more")
    a, b = [m["content"] for m in llm.requests[0]["messages"][-2:]]; assert a == "News about Mars: Landing." and b.startswith("tell me more")
    assert any(m.get("untrusted") for m in j.brain.messages)

def test_broken_check_does_not_stop_the_rest(w, monkeypatch):
    def boom(_): raise RuntimeError("x")
    ran = []; monkeypatch.setattr(watch.Watcher, "ALWAYS", (("a", boom, 1), ("b", lambda _: ran.append(1), 1))); w.step(); assert ran
