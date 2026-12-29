"""Looking out for you. Checks run in the background; anything worth saying waits in a queue
until Jarvis is not in the middle of a conversation, then he speaks up first."""
import hashlib
import html
import re
import shutil
import threading
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

import psutil

from .config import HOME, read_json, write_json

PARTIAL = {".crdownload", ".part", ".partial", ".tmp", ".download", ".opdownload"}
KINDS = ("news", "website", "folder", "app")
EVERY = {"news": 1800, "website": 600, "folder": 10, "app": 10}
FAILURES_BEFORE_TELLING = 5


class WatchError(Exception):
    pass


class FolderScan:
    """Reports files that have newly and completely arrived in a folder."""
    def __init__(self, folder: Path):
        self.folder, self.sizes = folder, {}
        self.seen = {self._id(p) for p in self._files()}

    @staticmethod
    def _id(p):
        return p.stat().st_ino or p.name

    def _files(self):
        try:
            return [p for p in self.folder.iterdir() if p.is_file() and not p.name.startswith((".", "~$"))
                    and p.name.lower() != "desktop.ini" and p.suffix.lower() not in PARTIAL]
        except OSError:
            return []

    def new(self) -> list[str]:
        done, sizes = [], {}
        for p in self._files():
            try:
                key, size = self._id(p), p.stat().st_size
            except OSError:
                continue
            if key in self.seen or any(p.with_name(p.name + ext).exists() for ext in PARTIAL):
                continue
            if size and self.sizes.get(key) == size:  # stopped growing
                self.seen.add(key)
                done.append(p.name)
            sizes[key] = size
        self.sizes = sizes
        return done


def page_text(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; personal page watcher)"})
    with urllib.request.urlopen(req, timeout=20) as r:
        raw = r.read(2_000_000).decode(r.headers.get_content_charset() or "utf-8", "replace")
    raw = re.sub(r"(?is)<(script|style|noscript)\b.*?</\1>", " ", raw)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", raw))).strip()


def headlines(topic: str) -> list[dict]:
    from ddgs import DDGS
    recent, found = datetime.now(timezone.utc) - timedelta(days=2), []
    for r in DDGS().news(topic, max_results=10):
        try:
            when = datetime.fromisoformat(r.get("date") or "")
            if when.tzinfo and when < recent:
                continue
        except ValueError:
            pass
        found.append({"title": r["title"], "url": r["url"]})
    return found


def running(app: str) -> bool:
    want = app.lower().replace(" ", "")
    return any(want in (p.info["name"] or "").lower().replace(" ", "") for p in psutil.process_iter(["name"]))


def on_a_call() -> bool:
    """Is another program using the microphone? Windows keeps a record of this; elsewhere we can't tell."""
    try:
        import winreg
    except ImportError:
        return False
    base = r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone"

    def in_use(path):
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
            for i in range(winreg.QueryInfoKey(key)[0]):
                name = winreg.EnumKey(key, i)
                if name == "NonPackaged":
                    if in_use(path + "\\" + name):
                        return True
                    continue
                if "python" in name.lower():  # that's Jarvis
                    continue
                try:
                    with winreg.OpenKey(key, name) as app:
                        if winreg.QueryValueEx(app, "LastUsedTimeStop")[0] == 0:
                            return True
                except OSError:
                    pass
        return False
    try:
        return in_use(base)
    except OSError:
        return False


class Watcher:
    def __init__(self, cfg):
        self.cfg = cfg
        self.lock = threading.RLock()
        self.watches = read_json(HOME / "watches.json", [])
        self.notices = []  # {"text", "urgent", "outside"}
        self.quiet_until = 0.0
        self.said, self.scans, self.next_run = {}, {}, {}
        self.downloads = FolderScan(Path.home() / "Downloads")
        self.high_memory = 0
        self.pointer, self.last_move, self.session_start = None, time.time(), time.time()

    # ---------- speaking up ----------

    def tell(self, text, urgent=False, outside=False, check_in=False, fact=None):
        with self.lock:
            self.notices.append({"text": text, "urgent": urgent, "outside": outside, "check_in": check_in, "fact": fact})

    def present(self) -> bool:
        """Has the mouse moved in the last few minutes? Unknown counts as yes."""
        return self.pointer is None or time.time() - self.last_move < 300

    def once_per(self, key, seconds) -> bool:
        """True if this has not been said within `seconds`."""
        if time.time() - self.said.get(key, 0) < seconds:
            return False
        self.said[key] = time.time()
        return True

    def quiet_now(self) -> bool:
        if time.time() < self.quiet_until:
            return True
        start, end, hour = self.cfg.quiet_from_hour, self.cfg.quiet_to_hour, datetime.now().hour
        return start <= hour < end if start <= end else hour >= start or hour < end

    def ready(self) -> list[dict]:
        """Notices to say now. In quiet hours and during calls only urgent ones come out; the rest wait."""
        with self.lock:
            if not self.notices:
                return []
            quiet = self.quiet_now() or on_a_call()
            out = [n for n in self.notices if n["urgent"] or not quiet]
            self.notices = [n for n in self.notices if n not in out]
        return out

    # ---------- always-on checks ----------

    def check_battery(self):
        b = psutil.sensors_battery() if hasattr(psutil, "sensors_battery") else None
        if not b or b.power_plugged:
            self.said.pop("battery10", None)
            self.said.pop("battery20", None)
        elif b.percent <= 10:
            if self.once_per("battery10", 86400):
                self.said["battery20"] = time.time()
                self.tell(f"The battery is down to {b.percent:.0f} percent. Please plug me in now.", urgent=True)
        elif b.percent <= 20 and self.once_per("battery20", 86400):
            self.tell(f"The battery is at {b.percent:.0f} percent. It would be wise to find the charger.")

    def check_disk(self):
        d = shutil.disk_usage(Path.home())
        if d.free < min(10e9, d.total * 0.1) and self.once_per("disk", 86400):
            self.tell(f"Your disk is nearly full. Only {d.free / 1e9:.0f} gigabytes are left. I can look through your Downloads if you like.")

    def check_memory(self):
        self.high_memory = self.high_memory + 1 if psutil.virtual_memory().percent >= 93 else 0
        if self.high_memory >= 3 and self.once_per("memory", 3 * 3600):
            use = {}
            for p in psutil.process_iter(["name", "memory_info"]):
                if p.info["memory_info"] and p.info["name"]:
                    use[p.info["name"]] = use.get(p.info["name"], 0) + p.info["memory_info"].rss
            top = max(use, key=use.get).removesuffix(".exe")
            self.tell(f"The computer is almost out of memory. {top} is using the most, so closing it would help.")

    def check_downloads(self):
        names = self.downloads.new()
        if len(names) == 1:
            self.tell(f"Your download has finished: {names[0]}.", outside=True)
        elif names:
            self.tell(f"{len(names)} downloads have finished.")

    def check_break(self):
        try:
            import pyautogui
            pos = tuple(pyautogui.position())
        except (Exception, SystemExit):
            return
        now = time.time()
        if pos != self.pointer:
            if now - self.last_move > 600:  # ten minutes away counts as a break
                self.session_start = now
            self.pointer, self.last_move = pos, now
        limit = self.cfg.break_reminder_minutes * 60
        if limit and now - self.last_move < 120 and now - self.session_start >= limit:
            self.session_start = now
            self.tell("You've been at this for quite a while. A short break and some water would do you good.")

    ALWAYS = (("battery", check_battery, 60), ("disk", check_disk, 1800), ("memory", check_memory, 30),
              ("downloads", check_downloads, 5), ("break", check_break, 30))

    # ---------- things you asked for ----------

    def add(self, kind: str, target: str, text: str = "") -> str:
        target = target.strip()
        if kind not in KINDS:
            raise WatchError(f"kind must be one of: {', '.join(KINDS)}")
        if not target:
            raise WatchError("target is missing")
        w = {"kind": kind, "target": target, "text": text.strip(), "state": None, "failures": 0}
        if kind == "website":
            if "://" not in target:
                w["target"] = "https://" + target
            if not w["target"].lower().startswith(("http://", "https://")):
                raise WatchError("Only web addresses can be watched.")
        elif kind == "folder" and not Path(target).is_dir():
            raise WatchError(f"There is no folder {target}")
        elif kind == "app" and not running(target):
            raise WatchError(f"{target} is not running, so I can't tell you when it closes.")
        with self.lock:
            if any(self._same(o, w) for o in self.watches):
                return "Already watching that."
            self.watches.append(w)
            self._save()
        return "Watching. The user will be told when something happens: " + self.describe(w)

    @staticmethod
    def _same(a, b):
        return all(a[k] == b[k] for k in ("kind", "target", "text"))

    @staticmethod
    def describe(w) -> str:
        return {"news": f"new headlines about {w['target']}", "folder": f"new files in {w['target']}",
                "app": f"{w['target']} closing",
                "website": f"{w['target']} " + (f"showing the words {w['text']!r}" if w["text"] else "changing")}[w["kind"]]

    def remove(self, text: str) -> list[str]:
        with self.lock:
            gone = [w for w in self.watches if text.lower().strip() in ("", "all", "everything")
                    or text.lower().strip() in self.describe(w).lower()]
            self.watches = [w for w in self.watches if w not in gone]
            for w in gone:
                self.scans.pop(w["target"], None)
                self.next_run.pop((w["kind"], w["target"], w["text"]), None)
            self._save()
        return [self.describe(w) for w in gone]

    def _save(self):
        write_json(HOME / "watches.json", self.watches)

    def check_watch(self, w) -> bool:
        """Look once. Returns True when this watch is finished."""
        kind, target = w["kind"], w["target"]
        if kind == "app":
            if running(target):
                return False
            self.tell(f"{target} has closed.")
            return True
        if kind == "folder":
            scan = self.scans.setdefault(target, FolderScan(Path(target)))
            names = scan.new()
            if names:
                self.tell(f"New in {Path(target).name}: {', '.join(names[:3])}" + (f" and {len(names) - 3} more." if len(names) > 3 else "."), outside=True)
            return False
        if kind == "website":
            page = page_text(target)
            if w["text"]:
                if w["text"].lower() not in page.lower():
                    return False
                self.tell(f"The page you asked me to watch now says {w['text']}. It's {target}")
                return True
            digest = hashlib.sha256(page.encode()).hexdigest()
            if w["state"] in (None, digest):
                w["state"] = digest
                return False
            self.tell(f"The page you asked me to watch has changed. It's {target}")
            return True
        found, seen = headlines(target), w["state"]
        fresh = [h for h in found if seen is not None and h["url"] not in seen]
        w["state"] = ((seen or []) + [h["url"] for h in found if h["url"] not in (seen or [])])[-200:]
        if fresh:
            self.tell(f"News about {target}: {fresh[0]['title']}." + (f" There are {len(fresh) - 1} more." if len(fresh) > 1 else ""), outside=True)
        return False

    # ---------- the loop ----------

    def step(self) -> None:
        now = time.time()
        for name, check, every in self.ALWAYS:
            if now >= self.next_run.get(name, 0) and name not in self.cfg.ignore:
                self.next_run[name] = now + every
                try:
                    check(self)
                except Exception as e:  # one broken check must not stop the others
                    print(f"  · could not check {name}: {e}", flush=True)
                    self.next_run[name] = now + 3600
        for w in list(self.watches):
            key = (w["kind"], w["target"], w["text"])
            if now < self.next_run.get(key, 0):
                continue
            self.next_run[key] = now + EVERY[w["kind"]]
            try:
                finished = self.check_watch(w)
                w["failures"] = 0
            except Exception:  # no internet, or the site is down: try again later
                finished = False
                w["failures"] += 1
                if w["failures"] == FAILURES_BEFORE_TELLING:
                    self.tell(f"I haven't been able to check on {self.describe(w)}. I'll keep trying.")
            with self.lock:
                if finished and w in self.watches:
                    self.watches.remove(w)
                    self.next_run.pop(key, None)
                self._save()

    def start(self) -> None:
        def loop():
            while True:
                self.step()
                time.sleep(2)
        threading.Thread(target=loop, daemon=True).start()

    def report(self) -> str:
        parts = []
        b = psutil.sensors_battery() if hasattr(psutil, "sensors_battery") else None
        if b:
            parts.append(f"battery {b.percent:.0f} percent, {'plugged in' if b.power_plugged else 'on battery'}")
        d = shutil.disk_usage(Path.home())
        parts.append(f"{d.free / 1e9:.0f} GB of disk free")
        parts.append(f"memory {psutil.virtual_memory().percent:.0f} percent used")
        with self.lock:
            parts.append("watching for " + "; ".join(map(self.describe, self.watches)) if self.watches else "no special watches")
        return ". ".join(parts) + "."
