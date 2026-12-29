"""What Jarvis remembers: facts about you, recent conversation, and reminders."""
import threading
import time

from .config import HOME, read_json, write_json

KEEP_MESSAGES = 200
TOPICS = ("school", "goals", "relationships", "health", "work", "likes", "plans", "other")


def _fact(text, about="other", at=0.0, follow_up=0.0, raised=0.0) -> dict:
    return {"text": text, "about": about if about in TOPICS else "other", "at": at or time.time(), "follow_up": follow_up, "raised": raised}


class Memory:
    def __init__(self):
        # Earlier versions stored plain sentences.
        self.facts = [_fact(f) if isinstance(f, str) else f for f in read_json(HOME / "facts.json", [])]
        self.history = read_json(HOME / "history.json", [])
        self.reminders = read_json(HOME / "reminders.json", [])
        self.lock = threading.Lock()

    def remember(self, text: str, about: str = "other", follow_up_days: float = 0) -> None:
        with self.lock:
            follow_up = time.time() + follow_up_days * 86400 if follow_up_days > 0 else 0.0
            if text.lower() not in (f["text"].lower() for f in self.facts):
                self.facts.append(_fact(text, about, follow_up=follow_up))
                write_json(HOME / "facts.json", self.facts)

    def raised(self, fact: dict) -> None:
        """Note that Jarvis brought this up, so it rests for a while."""
        with self.lock:
            fact["raised"], fact["follow_up"] = time.time(), 0.0
            write_json(HOME / "facts.json", self.facts)

    def forget(self, text: str) -> list[str]:
        """Forget matching facts, and the lines of saved conversation that mention them."""
        want = text.lower().strip()
        if not want:
            return []
        with self.lock:
            gone = [f["text"] for f in self.facts if want in f["text"].lower()]
            self.facts = [f for f in self.facts if want not in f["text"].lower()]
            self.history = [m for m in self.history if want not in m["content"].lower()]
            write_json(HOME / "facts.json", self.facts)
            write_json(HOME / "history.json", self.history)
        return gone

    def log(self, role: str, content: str) -> None:
        with self.lock:
            self.history = (self.history + [{"role": role, "content": content}])[-KEEP_MESSAGES:]
            write_json(HOME / "history.json", self.history)

    def add_reminder(self, minutes: float, text: str) -> None:
        with self.lock:
            self.reminders.append({"at": time.time() + minutes * 60, "text": text})
            write_json(HOME / "reminders.json", self.reminders)

    def next_reminders(self) -> str:
        with self.lock:
            rows = sorted(self.reminders, key=lambda r: r["at"])
        return "; ".join(f"{time.strftime('%a %H:%M', time.localtime(r['at']))} {r['text']}" for r in rows) or "none"

    def due_reminders(self) -> list[str]:
        now = time.time()
        with self.lock:
            due = [r["text"] for r in self.reminders if r["at"] <= now]
            if due:
                self.reminders = [r for r in self.reminders if r["at"] > now]
                write_json(HOME / "reminders.json", self.reminders)
        return due
