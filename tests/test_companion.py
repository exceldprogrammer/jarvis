import json, sys, time
from pathlib import Path
from types import SimpleNamespace as NS
import pytest
from jarvis import companion as C, config, startup, watch
from jarvis.companion import Companion

DAY = 86400

@pytest.fixture
def c(j):
    j.watcher.cfg = j.cfg; j.cfg.quiet_from_hour = j.cfg.quiet_to_hour = 0
    return j.companion

def fact(j, text, about="goals", age=3, **kw):
    j.memory.remember(text, about); f = j.memory.facts[-1]; f["at"] -= age * DAY; f.update(kw); return f

def test_learns_from_what_you_say_only_later(j, c, llm):
    llm.script = ["Good luck."]; j.answer("I have a maths exam on Friday and I'm nervous")
    c.step(); assert len(llm.requests) == 1  # still talking
    c.last_talk -= 301
    llm.script = [json.dumps({"facts": [{"fact": "The user has a maths exam on Friday.", "about": "school", "follow_up_days": 4}]}), ""]
    c.step(); f = j.memory.facts[0]
    assert f["about"] == "school" and 3.9 < (f["follow_up"] - time.time()) / DAY < 4.1 and c.state["pending"] == []
    sent = llm.requests[1]; assert "maths exam" in sent["messages"][1]["content"] and "Good luck" not in str(sent["messages"]) and sent["format"]["type"] == "object"
    c.step(); assert len(llm.requests) == 3
    llm.script = ["not json"]; c.heard("something long enough to learn from"); c.learn(); assert c.state["pending"] == [] and len(j.memory.facts) == 1

def test_follow_up_day_comes_first_and_then_rests(j, c, monkeypatch):
    fact(j, "old goal"); f = fact(j, "exam", "school", follow_up=time.time() - 5); fact(j, "trip", follow_up=time.time() + DAY)
    assert c.pick() is f
    j.memory.raised(f); monkeypatch.setattr(C.random, "random", lambda: .9)
    assert {c.pick()["text"] for _ in range(20)} == {"old goal"}
    monkeypatch.setattr(C.random, "random", lambda: .1); assert c.pick() is None

def test_reaches_out_and_talks_about_it(j, c, llm, monkeypatch):
    monkeypatch.setattr(C.random, "random", lambda: .9)
    f = fact(j, "The user wants to learn guitar."); c.state["next"] = 0
    llm.script = ["How is the guitar coming along?", ""]; c.step()
    assert j.speak_up() and j.ui.said == ["How is the guitar coming along?"] and f["raised"] and c.state["waiting"]
    assert c.state["next"] > time.time() + 89 * 60
    llm.script = ["Keep at it."]; j.answer("slowly")
    assert "ask about: The user wants to learn guitar." in llm.requests[-1]["messages"][-1]["content"] and not c.state["waiting"]
    llm.script = ["Good."]; j.answer("thanks"); assert "ask about" not in llm.requests[-1]["messages"][-1]["content"]

def test_private_things_are_not_said_out_loud(j, c, llm):
    f = fact(j, "The user argued with Ada.", "relationships"); assert c.opener(f) in C.PRIVATE_OPENERS and llm.requests == []

def test_not_at_a_bad_time(j, c, monkeypatch):
    c.state["next"] = 0; assert c.due()
    c.last_talk = time.time(); assert not c.due(); c.last_talk = 0
    j.watcher.pointer = (1, 1); j.watcher.last_move -= 400; assert not c.due(); j.watcher.last_move = time.time()
    j.watcher.quiet_until = time.time() + 9; assert not c.due(); j.watcher.quiet_until = 0
    j.cfg.check_ins = "off"; assert not c.due()

def test_backs_off_when_ignored(j, c, llm, monkeypatch):
    monkeypatch.setattr(C.random, "uniform", lambda a, b: a); gaps = []
    for _ in range(6):
        llm.script = ["How are you?"]; c.reach_out(); gaps.append(round((c.state["next"] - time.time()) / 60)); j.speak_up()
    assert gaps == [90, 180, 360, 720, 720, 720]
    llm.script = ["Good."]; j.answer("hey"); assert c.state["ignored"] == 0

def test_dropped_if_you_started_talking(j, c, llm):
    llm.script = ["How are you?"]; c.reach_out(); c.last_talk = time.time(); assert not j.speak_up() and not c.state["waiting"]

def test_brain_failure_and_odd_openers(j, c, llm):
    f = fact(j, "The user is saving for a car."); llm.script = [""]; assert "saving for a car" in c.opener(f)
    llm.server.shutdown(); llm.server.server_close(); assert c.opener(f) == ""

def test_forget_is_real(j, c, llm):
    llm.script = ["Sorry to hear.", [("forget", {"text": "Ada"})], "Forgotten."]; fact(j, "The user is dating Ada.")
    j.answer("Ada and I broke up"); j.answer("please forget all of that")
    assert j.memory.facts == [] and c.state["pending"] == [] and not any("Ada" in m["content"] for m in j.memory.history)

def test_old_memory_file_still_works(j):
    (config.HOME / "facts.json").write_text('["Sam likes jazz."]'); from jarvis.memory import Memory
    assert Memory().facts[0]["text"] == "Sam likes jazz."

def test_check_in_setting(j, c):
    assert "off" in j.tools.call("set_check_ins", {"how_often": "off"}, False)[0] and config.load().check_ins == "off"
    assert j.tools.call("set_check_ins", {"how_often": "hourly"}, False)[0].startswith("Error"); (config.HOME / "config.json").unlink()

def test_start_with_windows(j, monkeypatch, tmp_path):
    assert "only works on Windows" in j.tools.call("start_with_computer", {"on": True}, False)[0]
    monkeypatch.setattr(startup.sys, "platform", "win32"); monkeypatch.setenv("APPDATA", str(tmp_path)); monkeypatch.setattr(startup, "FOLDER", Path("/x/José 100%"))
    j.tools.call("start_with_computer", {"on": True}, False); text = startup.file().read_bytes().decode()
    assert startup.is_on() and 'José 100%%/start_windows.bat" --startup\r\n' in text and "\r\r" not in text
    j.tools.call("start_with_computer", {"on": "false"}, False); assert not startup.is_on()

def test_waits_during_calls(j, monkeypatch):
    apps = {"NonPackaged": {"C:#Python313#python.exe": 0, "C:#zoom.exe": 5}, "Teams": 7}
    class Key:
        def __init__(s, n): s.n = n
        def __enter__(s): return s
        def __exit__(s, *a): pass
    def open_(root, path): return Key(root.n[path] if isinstance(root, Key) else apps["NonPackaged"] if path.endswith("NonPackaged") else apps)
    monkeypatch.setitem(sys.modules, "winreg", NS(HKEY_CURRENT_USER=0, OpenKey=open_, QueryInfoKey=lambda k: (len(k.n), 0, 0),
        EnumKey=lambda k, i: list(k.n)[i], QueryValueEx=lambda k, _: (k.n, 11)))
    j.watcher.cfg.quiet_from_hour = j.watcher.cfg.quiet_to_hour = 0
    assert not watch.on_a_call(); apps["NonPackaged"]["C:#zoom.exe"] = 0; assert watch.on_a_call()
    j.watcher.tell("hi"); assert j.watcher.ready() == []; apps["NonPackaged"]["C:#zoom.exe"] = 5; assert len(j.watcher.ready()) == 1
