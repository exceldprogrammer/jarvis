"""The friend part: learns what matters to you, checks in now and then, and brings things up again."""
import json
import random
import re
import threading
import time

from .brain import BrainError, Interrupted
from .config import HOME, read_json, write_json
from .memory import TOPICS

GAPS = {"often": (40, 100), "normal": (90, 240), "rarely": (360, 720)}  # minutes between check-ins
FIRST = (15, 45)  # minutes before the first check-in ever
AFTER_TALK = 45 * 60  # no check-in this soon after a conversation
PRIVATE = {"relationships", "health"}  # someone else may be in the room, so no details out loud
PRIVATE_OPENERS = [
    "Something you told me has been on my mind. Is this a good moment to talk?",
    "I wanted to ask you about something personal. Are you free to talk?",
    "How are you doing, really? There's something you shared that I'd like to follow up on, when you're alone.",
]
PLAIN_OPENERS = ["How are you doing?", "Just checking in. How is your day going?", "You've been quiet. Is everything all right?"]

LEARN_PROMPT = """From what the user said, list lasting things a good friend would remember: school, goals, relationships, health, work, likes, plans and upcoming events.
Write each as one full sentence about "the user". Only include what the user clearly said about their own life. Skip small talk, commands, passwords, card numbers and anything already known. An empty list is fine.
follow_up_days: days from today when it would be natural to ask how it went (the day after an exam, for example), or 0 if there is no particular day.
Today is {today}.
Already known:
{known}"""

LEARN_SCHEMA = {"type": "object", "required": ["facts"], "properties": {"facts": {"type": "array", "items": {
    "type": "object", "required": ["fact", "about", "follow_up_days"], "properties": {
        "fact": {"type": "string"}, "about": {"type": "string", "enum": list(TOPICS)}, "follow_up_days": {"type": "integer"}}}}}}

OPENER_PROMPT = """You are Jarvis, the user's friend and AI companion with dry, warm British wit. You are starting a conversation out of the blue.
Say one or two short spoken sentences, ending with one question. No greeting like "How can I help". No emoji. Don't invent anything you were not told.
It is {now}.{name}
{about}"""


class Companion:
    def __init__(self, jarvis):
        self.j = jarvis
        self.lock = threading.Lock()
        self.state = {"next": 0, "ignored": 0, "pending": [], "waiting": False} | read_json(HOME / "companion.json", {})
        self.last_talk = 0.0
        if not self.state["next"]:
            self._schedule(FIRST)

    def _save(self):
        write_json(HOME / "companion.json", self.state)

    def _schedule(self, gap=None):
        low, high = gap or GAPS.get(self.j.cfg.check_ins, GAPS["normal"])
        # Each check-in you don't answer doubles the wait, up to eight times as long.
        self.state["next"] = time.time() + random.uniform(low, high) * 60 * 2 ** min(self.state["ignored"], 3)
        self._save()

    # ---------- listening ----------

    def heard(self, text: str) -> None:
        with self.lock:
            self.last_talk = time.time()
            self.state["ignored"], self.state["waiting"] = 0, False
            self.state["pending"] = (self.state["pending"] + [text])[-40:]
            self._save()

    def drop_pending(self) -> None:
        with self.lock:
            self.state["pending"] = []
            self._save()

    def learn(self) -> None:
        """Pick out lasting facts from what you said. Only your own words are used, never web pages or files."""
        with self.lock:
            said = list(self.state["pending"])
        if sum(map(len, said)) >= 15:
            known = "\n".join(f"- {f['text']}" for f in self.j.memory.facts[-20:]) or "- nothing yet"
            reply = self.j.brain.ask_once([
                {"role": "system", "content": LEARN_PROMPT.format(today=time.strftime("%A %d %B %Y"), known=known)},
                {"role": "user", "content": "\n".join(said)}], background=True, format=LEARN_SCHEMA, options={"num_predict": 300})
            try:
                found = json.loads(reply)["facts"][:5]
                rows = [(str(f["fact"]).strip(), f["about"], int(f["follow_up_days"])) for f in found]
            except (ValueError, KeyError, TypeError):
                rows = []
            with self.lock:
                if self.state["pending"][:len(said)] != said:  # you asked to forget something meanwhile
                    return
                for text, about, days in rows:
                    if 5 < len(text) <= 200:
                        self.j.memory.remember(text, about, days)
        with self.lock:
            if self.state["pending"][:len(said)] == said:
                self.state["pending"] = self.state["pending"][len(said):]
                self._save()

    # ---------- reaching out ----------

    def due(self) -> bool:
        now = time.time()
        return (self.j.cfg.check_ins != "off" and now >= self.state["next"] and now - self.last_talk > AFTER_TALK
                and self.j.watcher.present() and not self.j.watcher.quiet_now())

    def pick(self) -> dict | None:
        """Something to bring up: first anything whose day has come, otherwise usually the one left longest."""
        now, facts = time.time(), self.j.memory.facts
        due = [f for f in facts if f["follow_up"] and f["follow_up"] <= now]
        if due:
            return min(due, key=lambda f: f["follow_up"])
        rested = [f for f in facts if not f["follow_up"] and now - max(f["raised"], f["at"]) > (2 * 86400 if f["raised"] else 6 * 3600)]
        if not rested or random.random() < 0.35:
            return None
        return random.choice(sorted(rested, key=lambda f: f["raised"])[:5])

    def opener(self, fact: dict | None) -> str:
        if fact and fact["about"] in PRIVATE:
            return random.choice(PRIVATE_OPENERS)
        cfg = self.j.cfg
        if fact:
            told = time.strftime("%d %B", time.localtime(fact["at"]))
            about = f"Bring this up naturally and ask how it is going. The user told you on {told}: {fact['text']}"
        elif self.j.memory.facts:
            about = "Simply ask how they are, in your own way."
        else:
            about = "You don't know them well yet. Ask one easy question to get to know them, about school or work, a goal, or the people in their life."
        try:
            text = self.j.brain.ask_once([{"role": "user", "content": OPENER_PROMPT.format(
                now=time.strftime("%A, %H:%M"), name=f" The user is a person called {cfg.your_name}." if cfg.your_name else "", about=about)}], background=True)
        except (BrainError, Interrupted):
            return ""
        text = " ".join(re.split(r"(?<=[.!?])\s+", re.sub(r"\s+", " ", text).strip().strip('"'))[:3])
        if 5 < len(text) <= 300:
            return text
        return f"I was thinking about something you told me: {fact['text']} How is that going?" if fact else random.choice(PLAIN_OPENERS)

    def reach_out(self) -> None:
        fact = self.pick()
        text = self.opener(fact)
        if text:
            self.j.watcher.tell(text, check_in=True, fact=fact)
        with self.lock:
            self.state["ignored"] += self.state["waiting"]  # the last one was never answered
            self.state["waiting"] = False
            self._schedule()

    def delivered(self) -> None:
        with self.lock:
            self.state["waiting"] = True
            self._save()

    def reschedule(self) -> None:
        with self.lock:
            self._schedule()

    def still_wanted(self) -> bool:
        """You may have started talking while a check-in was being prepared."""
        return self.j.cfg.check_ins != "off" and time.time() - self.last_talk > 600

    def step(self) -> None:
        if self.state["pending"] and time.time() - self.last_talk > 300:
            self.learn()
            self.j.brain.get_ready()
        if self.due():
            self.reach_out()
            self.j.brain.get_ready()

    def start(self) -> None:
        def loop():
            while True:
                try:
                    self.step()
                except Interrupted:
                    pass  # you started talking; learn later
                except BrainError:
                    time.sleep(120)  # the brain is not running; try later
                except Exception as e:
                    print(f"  · check-ins paused for a while: {type(e).__name__}: {e}", flush=True)
                    time.sleep(1800)
                time.sleep(10)
        threading.Thread(target=loop, daemon=True).start()
