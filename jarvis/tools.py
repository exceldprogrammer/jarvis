"""Everything Jarvis can do on the computer, and the rule for when it must ask first."""
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import webbrowser
from datetime import datetime
from pathlib import Path

from . import config, startup
from .config import HOME
from .skills import SkillError, extract_code
from .watch import WatchError

# Risk levels
SAFE = "safe"        # never asks
QUIET = "quiet"      # asks only when untrusted text is in the conversation
CONTROL = "control"  # acts on the computer
DANGER = "danger"    # always asks


class ToolError(Exception):
    pass


REGISTRY = {}


def tool(description, risk=SAFE, untrusted=False, **params):
    """params: name=(json type, description) or (json type, description, "optional")"""
    def register(fn):
        REGISTRY[fn.__name__] = {
            "fn": fn, "risk": risk, "untrusted": untrusted,
            "types": {k: v[0] for k, v in params.items()},
            "schema": {"type": "function", "function": {
                "name": fn.__name__, "description": description,
                "parameters": {"type": "object",
                               "properties": {k: {"type": v[0], "description": v[1]} for k, v in params.items()},
                               "required": [k for k, v in params.items() if len(v) == 2]}}},
        }
        return fn
    return register


def must_ask(risk: str, autonomy: str, untrusted: bool) -> bool:
    """untrusted: text from the web, a file or the screen is in the conversation and could be steering Jarvis."""
    if risk == DANGER:
        return True
    if risk == CONTROL:
        return autonomy == "careful" or (untrusted and autonomy == "balanced")
    return risk == QUIET and untrusted


# ---------- information ----------

@tool("Get the current date and time.")
def get_time(j):
    return datetime.now().strftime("%A %d %B %Y, %I:%M %p")


@tool("Get facts about this computer: system, disk space.")
def system_info(j):
    disk = shutil.disk_usage(Path.home())
    return f"{platform.system()} {platform.release()}, {os.cpu_count()} CPU threads, {disk.free / 1e9:.0f} GB free of {disk.total / 1e9:.0f} GB"


@tool("Search the internet for recent facts, such as news, weather or prices. Never for jokes, chat or advice.", untrusted=True, query=("string", "what to search for"))
def web_search(j, query):
    if not online():
        raise ToolError("There is no internet connection right now.")
    from ddgs import DDGS
    results = DDGS().text(query, max_results=5)
    return "\n\n".join(f"{r['title']}\n{r['href']}\n{r['body']}" for r in results) or "No results."


def online() -> bool:
    for host in ("1.1.1.1", "8.8.8.8"):
        try:
            socket.create_connection((host, 443), timeout=1.5).close()
            return True
        except OSError:
            pass
    return False


# ---------- memory ----------

@tool("Save a lasting fact about the user, such as a goal, a person in their life or a plan.", risk=QUIET,
      fact=("string", "the fact, as a full sentence"),
      about=("string", "school, goals, relationships, health, work, likes, plans or other", "optional"),
      follow_up_days=("number", "days until it is natural to ask how it went, such as the day after an exam", "optional"))
def remember(j, fact, about="other", follow_up_days=0):
    j.memory.remember(fact, about, follow_up_days)
    return "Remembered."


@tool("Delete remembered facts that contain some text.", risk=QUIET, text=("string", "text in the fact"))
def forget(j, text):
    gone = j.memory.forget(text)
    j.brain.focus = ""
    j.companion.drop_pending()  # so it isn't learned again from this conversation
    return f"Forgot: {'; '.join(gone)}" if gone else "Nothing matched."


@tool("Remind the user of something later.", risk=QUIET, minutes=("number", "minutes from now"), text=("string", "what to remind them of"))
def set_reminder(j, minutes, text):
    if minutes <= 0:
        raise ToolError("minutes must be more than zero")
    j.memory.add_reminder(minutes, text)
    return f"Reminder set for {minutes:g} minutes from now."


# ---------- looking out for the user ----------

@tool("Keep an eye on something in the background and tell the user when it happens. Use when the user says watch, "
      "look out for, keep an eye on, or tell me when.", risk=CONTROL,
      kind=("string", "news = new headlines on a topic, website = a page changing, folder = new files arriving, app = a program closing"),
      target=("string", "the news topic, web address, folder such as Documents/Work, or app name"),
      text=("string", "website only: words to wait for on the page", "optional"))
def watch_for(j, kind, target, text=""):
    if kind == "folder":
        target = str(user_path(target))
    return j.watcher.add(kind, target, text)


@tool("Stop watching something.", risk=QUIET, text=("string", "words from what is being watched, or all"))
def stop_watching(j, text):
    gone = j.watcher.remove(text)
    return f"Stopped watching: {'; '.join(gone)}" if gone else "Nothing being watched matches that."


@tool("Give a status report: battery, disk, memory, what is being watched and upcoming reminders.")
def status_report(j):
    return f"{j.watcher.report()} Upcoming reminders: {j.memory.next_reminders()}."


@tool("Stay silent for a while, except for reminders and urgent warnings.", risk=QUIET, minutes=("number", "how long; 0 to speak up again"))
def do_not_disturb(j, minutes):
    import time
    j.watcher.quiet_until = time.time() + max(0, minutes) * 60
    return f"Quiet for {minutes:g} minutes." if minutes > 0 else "Speaking up again."


@tool("Change how often Jarvis starts a friendly chat on its own.", risk=QUIET, how_often=("string", "off, rarely, normal or often"))
def set_check_ins(j, how_often):
    if how_often not in ("off", "rarely", "normal", "often"):
        raise ToolError("how_often must be off, rarely, normal or often")
    j.cfg.check_ins = how_often
    config.save(j.cfg)
    j.companion.reschedule()
    return f"Check-ins are now: {how_often}."


@tool("Turn starting Jarvis automatically with Windows on or off.", risk=CONTROL, on=("boolean", "true or false"))
def start_with_computer(j, on):
    if not startup.supported():
        raise ToolError("That only works on Windows for now.")
    on = on if isinstance(on, bool) else str(on).lower() in ("true", "yes", "on", "1")
    startup.turn_on() if on else startup.turn_off()
    return "Jarvis will start with the computer." if on else "Jarvis will no longer start by itself."


# ---------- apps and websites ----------

@tool("Open an app installed on this computer.", risk=CONTROL, name=("string", "app name, such as Spotify"))
def open_app(j, name):
    apps = installed_apps()
    want = name.lower().strip()
    if not want:
        raise ToolError("Which app?")
    match = next((a for a in apps if a.lower() == want), None) or min(
        (a for a in apps if want in a.lower()), key=len, default=None)
    if not match:
        raise ToolError(f"No installed app matches {name!r}.")
    target = apps[match]
    if sys.platform == "win32":
        subprocess.Popen(["explorer.exe", "shell:AppsFolder\\" + target])
    elif sys.platform == "darwin":
        subprocess.run(["open", target], check=True)
    else:
        subprocess.Popen(["gtk-launch", target], start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return f"Opened {match}."


def installed_apps() -> dict[str, str]:
    if sys.platform == "win32":
        out = subprocess.run(["powershell", "-NoProfile", "-Command",
                              "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-StartApps | ConvertTo-Json"],
                             capture_output=True, text=True, encoding="utf-8", timeout=30).stdout
        rows = json.loads(out or "[]")
        return {r["Name"]: r["AppID"] for r in (rows if isinstance(rows, list) else [rows])}
    if sys.platform == "darwin":
        roots = [Path("/Applications"), Path("/System/Applications"), Path.home() / "Applications"]
        return {p.stem: str(p) for r in roots for pattern in ("*.app", "*/*.app") for p in r.glob(pattern)}
    apps = {}
    for root in (Path("/usr/share/applications"), Path("/var/lib/snapd/desktop/applications"),
                 Path("/var/lib/flatpak/exports/share/applications"), Path.home() / ".local/share/applications"):
        for p in root.glob("*.desktop"):
            m = re.search(r"^Name=(.+)$", p.read_text("utf-8", errors="replace"), re.M)
            if m:
                apps[m[1]] = p.stem
    return apps


@tool("Open a website in the browser.", risk=CONTROL, url=("string", "full address, such as https://youtube.com"))
def open_website(j, url):
    if "://" not in url:
        url = "https://" + url
    if not url.lower().startswith(("http://", "https://")):
        raise ToolError("Only web addresses can be opened.")
    webbrowser.open(url)
    return f"Opened {url}"


# ---------- mouse, keyboard, screen ----------

def gui():
    try:
        import pyautogui
    except (Exception, SystemExit) as e:  # it exits outright when Linux has no tkinter
        raise ToolError(f"Mouse and keyboard control is not available: {e}") from e
    return pyautogui


def on_screen(x, y):
    w, h = gui().size()
    if not (0 <= x < w and 0 <= y < h):
        raise ToolError(f"({x}, {y}) is off the screen, which is {w} by {h}.")


@tool("Get the mouse position and the screen size.")
def mouse_position(j):
    p, s = gui().position(), gui().size()
    return f"Mouse at x={p[0]}, y={p[1]}. Screen is {s[0]} by {s[1]}."


@tool("Move the mouse pointer to a point on the screen.", risk=CONTROL, x=("integer", "pixels from the left"), y=("integer", "pixels from the top"))
def move_mouse(j, x, y):
    on_screen(x, y)
    gui().moveTo(x, y, duration=0.4)
    return f"Mouse moved to {x}, {y}."


@tool("Click the mouse where the pointer is now.", risk=CONTROL,
      button=("string", "left, right or middle", "optional"), times=("integer", "2 for a double click", "optional"))
def click(j, button="left", times=1):
    if button not in ("left", "right", "middle") or not 1 <= times <= 3:
        raise ToolError("button must be left, right or middle, and times 1 to 3")
    gui().click(button=button, clicks=times, interval=0.1)
    return "Clicked."


@tool("Drag with the left button held, from the pointer to a point.", risk=CONTROL, x=("integer", "pixels from the left"), y=("integer", "pixels from the top"))
def drag_mouse(j, x, y):
    on_screen(x, y)
    gui().dragTo(x, y, duration=0.6, button="left")
    return "Dragged."


@tool("Scroll the page under the mouse.", risk=CONTROL, direction=("string", "up or down"), steps=("integer", "how far, 1 to 20", "optional"))
def scroll(j, direction, steps=5):
    if direction not in ("up", "down"):
        raise ToolError("direction must be up or down")
    steps = max(1, min(20, steps))
    gui().scroll((120 if sys.platform == "win32" else 1) * (steps if direction == "up" else -steps))
    return f"Scrolled {direction}."


@tool("Type text with the keyboard into whatever is focused.", risk=CONTROL, text=("string", "the text to type"))
def type_text(j, text):
    g = gui()
    if text.isascii():
        g.write(text, interval=0.01)
    else:  # the keyboard library can only type plain ASCII
        import pyperclip
        pyperclip.copy(text)
        g.hotkey("command" if sys.platform == "darwin" else "ctrl", "v")
    return "Typed."


@tool("Press one key or a shortcut. Also volumeup, volumedown, volumemute, playpause.", risk=CONTROL,
      keys=("string", "keys joined with +, such as enter or ctrl+c"))
def press_keys(j, keys):
    g = gui()
    parts = [k.strip().lower() for k in keys.split("+") if k.strip()]
    bad = [k for k in parts if k not in g.KEYBOARD_KEYS]
    if bad or not parts:
        raise ToolError(f"Unknown keys: {bad or keys}")
    g.hotkey(*parts)
    return f"Pressed {'+'.join(parts)}."


def screenshot() -> bytes:
    import io

    import mss
    from PIL import Image
    try:
        with mss.MSS() as s:
            shot = s.grab(s.monitors[1])
    except Exception as e:
        raise ToolError(f"Could not capture the screen: {e}") from e
    img = Image.frombytes("RGB", shot.size, shot.rgb)
    img.thumbnail((1280, 1280))
    out = io.BytesIO()
    img.save(out, "PNG")
    return out.getvalue()


@tool("Look at the screen and answer a question about it.", untrusted=True, question=("string", "what to find out"))
def look_at_screen(j, question):
    return j.brain.ask_once([{"role": "user", "content": question, "images": [screenshot()]}])


@tool("Find something on the screen by its description and click it.", risk=CONTROL,
      target=("string", "what to click, such as the blue Save button"))
def click_on(j, target):
    reply = j.brain.ask_once([{"role": "user", "images": [screenshot()], "content":
        f'Find this in the screenshot: {target}\nReply only with JSON: {{"found": true, "x": 0, "y": 0}} '
        "where x and y are the centre of it on a scale from 0 to 1000 across and down the image."}])
    m = re.search(r"\{.*?\}", reply, re.S)
    try:
        spot = json.loads(m[0]) if m else {}
        x, y = float(spot["x"]), float(spot["y"])
    except (ValueError, KeyError, TypeError):
        spot = {}
    if not spot.get("found") or not (0 <= x <= 1000 and 0 <= y <= 1000):
        raise ToolError(f"I could not find {target} on the screen.")
    w, h = gui().size()
    px, py = min(w - 1, int(x / 1000 * w)), min(h - 1, int(y / 1000 * h))
    gui().moveTo(px, py, duration=0.5)
    gui().click()
    return f"Clicked at {px}, {py}, my best guess for {target}. Check the screen if it matters."


# ---------- files ----------

def user_path(path: str) -> Path:
    p = Path(path).expanduser()
    p = (p if p.is_absolute() else Path.home() / p).resolve()
    if not p.is_relative_to(Path.home().resolve()):
        raise ToolError("I only work with files inside your home folder.")
    if p.is_relative_to(HOME.resolve()):
        raise ToolError("That is my own settings folder, which I don't change this way.")
    return p


@tool("List what is in a folder.", untrusted=True, folder=("string", "such as Downloads or Documents/Work"))
def list_folder(j, folder):
    p = user_path(folder)
    if not p.is_dir():
        raise ToolError(f"There is no folder {p}")
    names = sorted(c.name + ("/" if c.is_dir() else "") for c in p.iterdir())
    return "\n".join(names[:100]) + (f"\n...and {len(names) - 100} more" if len(names) > 100 else "") or "Empty."


@tool("Read a text file.", untrusted=True, path=("string", "such as Documents/notes.txt"))
def read_file(j, path):
    p = user_path(path)
    if not p.is_file():
        raise ToolError(f"There is no file {p}")
    with p.open(encoding="utf-8", errors="replace") as f:
        return f.read(8000)


@tool("Create a new text file.", risk=CONTROL, path=("string", "such as Documents/list.txt"), text=("string", "the contents"))
def write_file(j, path, text):
    p = user_path(path)
    if p.exists() and not j.ui.confirm(f"{p.name} already exists. Replace it?", str(p)):
        return "The user said no. Nothing was changed."
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, "utf-8")
    return f"Saved {p}"


@tool("Move a file or folder to the recycle bin.", risk=DANGER, path=("string", "such as Downloads/old.zip"))
def delete_file(j, path):
    p = user_path(path)
    if not p.exists() or p == Path.home().resolve():
        raise ToolError(f"I can't delete {p}")
    from send2trash import send2trash
    send2trash(str(p))
    return f"Moved {p.name} to the recycle bin."


# ---------- self-programming ----------

@tool("Teach yourself something new by writing a Python skill. Use when no other tool can do what the user wants, "
      "or to improve a skill you have.",
      name=("string", "short name, such as tip_calculator"), request=("string", "exactly what the skill must do"))
def create_skill(j, name, request):
    if name in REGISTRY:
        raise ToolError(f"{name} is already a built-in ability. Pick another name.")
    return j.skills.create(name, request, j.brain.write_code, j.ui.confirm, j.ui.status)


@tool("Delete a skill you wrote earlier.", risk=DANGER, name=("string", "the skill's name"))
def delete_skill(j, name):
    return j.skills.delete(name)


@tool("Write a program for the user and save it as a file. It is not run.", risk=CONTROL,
      filename=("string", "such as snake_game.py"), request=("string", "what the program must do"))
def write_program(j, filename, request):
    name = Path(filename).name
    code = extract_code(j.brain.write_code([
        {"role": "system", "content": "You are an expert programmer. Reply with the complete program in one code block and nothing else."},
        {"role": "user", "content": f"File name: {name}\n{request}"}]))
    return write_file(j, f"Documents/Jarvis/{name}", code)


# ---------- running tools ----------

class Toolbox:
    def __init__(self, jarvis):
        self.j = jarvis
        self.apps = None

    def app_names(self) -> list[str]:
        """Looked up once, because asking Windows takes a few seconds."""
        if self.apps is None:
            try:
                self.apps = list(installed_apps())
            except Exception:
                return []
        return self.apps

    def schemas(self, names=None) -> list[dict]:
        """The named tools, or all of them. Always in the same order."""
        found = [t["schema"] for n, t in REGISTRY.items() if names is None or n in names]
        for name, info in self.j.skills.load().items():
            if names is not None and name not in names:
                continue
            found.append({"type": "function", "function": {
                "name": name, "description": info["description"],
                "parameters": {"type": "object", "required": list(info["parameters"]),
                               "properties": {k: {"type": "string", "description": str(v)} for k, v in info["parameters"].items()}}}})
        return found

    def call(self, name: str, args: dict, untrusted: bool) -> tuple[str, bool]:
        """Run one tool. Returns its result and whether that result is untrusted text."""
        entry = REGISTRY.get(name)
        skill = None if entry else self.j.skills.load().get(name)
        if not entry and not skill:
            return f"Error: there is no tool called {name}.", False
        risk = entry["risk"] if entry else (CONTROL if skill["powers"] else SAFE)
        shown = ", ".join(f"{k}={v!r}" for k, v in args.items())
        try:
            if entry:
                args = {k: _convert(v, entry["types"].get(k)) for k, v in args.items()}
            if must_ask(risk, self.j.cfg.autonomy, untrusted) and not self.j.ui.confirm(
                    f"May I {name.replace('_', ' ')}?", shown):
                return "The user said no. Do not try again another way.", False
            self.j.ui.status(f"{name}({shown})"[:200])
            if entry:
                return str(entry["fn"](self.j, **args)), entry["untrusted"]
            return self.j.skills.run(name, args), bool(skill["powers"])
        except (ToolError, SkillError, WatchError) as e:
            return f"Error: {e}", bool(skill)
        except TypeError as e:
            return f"Error: wrong arguments for {name}: {e}", False
        except Exception as e:  # a failing tool must not end the conversation
            return f"Error: {type(e).__name__}: {e}", True


def _convert(value, kind):
    try:
        if kind == "integer":
            return int(float(value))
        if kind == "number":
            return float(value)
    except (TypeError, ValueError):
        raise ToolError(f"{value!r} is not a number") from None
    return value if kind != "string" or isinstance(value, str) else str(value)
