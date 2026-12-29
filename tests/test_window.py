import json, urllib.error, urllib.request as U
import pytest
from jarvis import config
from jarvis.__main__ import Settings
from jarvis.hub import Hub
from jarvis.ui import Window

@pytest.fixture
def w(j):
    h = Hub(); s = Settings(config.Config(), h); s.j = j; x = Window(h, s); x.hub, x.settings = h, s; yield x
    x.server.shutdown(); (config.HOME / "config.json").unlink(missing_ok=True)

def post(w, what, value=None, token=None, **h):
    r = U.Request(f"http://127.0.0.1:{w.port}/act", json.dumps({"do": what, "value": value}).encode(), {"X-Token": token or w.token, **h})
    return json.load(U.urlopen(r))

def test_only_this_window_gets_in(w):
    assert b"Jarvis" in U.urlopen(w.url).read()
    for bad in (f"http://127.0.0.1:{w.port}/", f"http://127.0.0.1:{w.port}/?t=wrong", f"http://localhost:{w.port}/?t={w.token}"):
        with pytest.raises(urllib.error.HTTPError, match="403"): U.urlopen(bad)
    with pytest.raises(urllib.error.HTTPError, match="403"): post(w, "stop", token="x")
    with pytest.raises(urllib.error.HTTPError, match="403"): post(w, "stop", Origin="https://evil.example")
    assert not w.hub.stopped

def test_buttons(w):
    post(w, "say", " hi "); post(w, "talk"); post(w, "mute", True); post(w, "decide", True); post(w, "stop")
    assert list(w.hub.typed) == ["hi"] and w.hub.take_talk() and not w.hub.take_talk() and w.hub.muted and w.hub.decision is True and w.hub.stopped
    assert post(w, "wake_sensitivity", "high")["wake_sensitivity"] == "high" and config.load().wake_sensitivity == "high"
    for what, value in (("wake_sensitivity", "max"), ("voice", "../x"), ("brain", "evil"), ("nonsense", 1), ("startup", True)):
        with pytest.raises(urllib.error.HTTPError, match="400"): post(w, what, value)
    r = post(w, "report"); assert "RAM" in r and "Sam" not in r

def test_live_updates(w):
    r = U.urlopen(f"http://127.0.0.1:{w.port}/events?t={w.token}"); read = lambda: json.loads(r.readline()[6:] + r.readline())
    assert read()["state"] == "starting"; w.hub.set(state="thinking"); assert read() == {"state": "thinking"}
