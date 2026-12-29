"""What the window shows and what is clicked in it. The voice loop and the window only meet here."""
import json
import platform
import queue
import threading
import time
from collections import deque

VERSION = 4


class Hub:
    def __init__(self):
        self.lock = threading.Lock()
        self.viewers = []
        self.shown = {"state": "starting", "you": "", "jarvis": "", "notice": "", "ask": None, "muted": False, "mic": True}
        self.typed, self.talk = deque(), False
        self.stopped = False  # the user asked Jarvis to stop talking
        self.decision = None
        self.muted = False
        self.times, self.problems = {}, deque(maxlen=5)
        self.last_level = 0.0

    # ---------- to the window ----------

    def send(self, message: dict) -> None:
        with self.lock:
            for q in self.viewers:
                if q.qsize() < 200:
                    q.put(message)

    def set(self, **fields) -> None:
        if any(self.shown.get(k) != v for k, v in fields.items()):
            self.shown.update(fields)
            self.send(fields)

    def set_level(self, level: float) -> None:
        if time.time() - self.last_level > 0.09:
            self.last_level = time.time()
            self.send({"level": round(level, 4)})

    def speaking(self, loudness: list) -> None:
        self.set(state="speaking")
        self.send({"loudness": loudness})

    def problem(self, text: str) -> None:
        self.problems.append(f"{time.strftime('%H:%M')} {text}")
        self.set(notice=text)

    def timing(self, name: str, seconds: float) -> None:
        self.times[name] = round(seconds, 1)
        self.send({"times": self.times})

    def view(self) -> queue.Queue:
        q = queue.Queue()
        q.put(self.shown | {"times": self.times})
        with self.lock:
            self.viewers.append(q)
        return q

    def leave(self, q) -> None:
        with self.lock:
            self.viewers.remove(q)

    # ---------- from the window ----------

    def take_talk(self) -> bool:
        talk, self.talk = self.talk, False
        return talk

    def stop(self) -> None:
        self.stopped = True

    def report(self, cfg) -> str:
        """For asking for help. Has no conversation, names or files in it."""
        import psutil
        return "\n".join([
            f"Jarvis {VERSION}, {platform.system()} {platform.release()}, Python {platform.python_version()}",
            f"{platform.processor() or platform.machine()}, {psutil.virtual_memory().total / 1e9:.0f} GB RAM, {psutil.virtual_memory().percent:.0f}% used",
            f"Brain {cfg.model}, voice {cfg.voice}, wake {cfg.wake_sensitivity}, microphone {'yes' if self.shown['mic'] else 'NOT FOUND'}",
            f"Last times in seconds: {json.dumps(self.times)}",
            "Problems: " + ("; ".join(self.problems) or "none")])
