"""Start Jarvis:  python -m jarvis          (voice)
                  python -m jarvis --text   (keyboard)"""
import argparse
import re
import socket
import sys
import threading
import time
from datetime import datetime

from . import config, startup
from .brain import Brain, BrainError
from .companion import Companion
from .memory import Memory
from .skills import Skills
from .tools import Toolbox
from .watch import Watcher

GOODBYE = re.compile(r"(goodbye|good bye|bye|shut ?down|go to sleep|exit|quit)( now)?( jarvis)?[.!]?", re.I)


class Jarvis:
    def __init__(self, cfg, ui):
        self.cfg, self.ui = cfg, ui
        self.memory, self.skills = Memory(), Skills()
        self.watcher = Watcher(cfg)
        self.tools, self.brain = Toolbox(self), Brain(self)
        self.companion = Companion(self)

    def start(self) -> None:
        self.watcher.start()
        self.companion.start()

    def greeting(self) -> str:
        hour = datetime.now().hour
        part = "morning" if 4 <= hour < 12 else "afternoon" if 12 <= hour < 18 else "evening"
        name = f", {self.cfg.your_name}" if self.cfg.your_name else ""
        return f"Good {part}{name}. I'm online, and I'll keep an eye on things."

    def speak_up(self) -> bool:
        """Say anything that needs saying without being asked. Returns True if something was said."""
        said = [{"text": f"A reminder for you: {r}"} for r in self.memory.due_reminders()]
        said += [n for n in self.watcher.ready() if not n["check_in"] or self.companion.still_wanted()]
        for n in said:
            self.ui.speak_first(n["text"])
            self.brain.spoke_first(n["text"], n.get("outside", False))
            if n.get("fact"):
                self.brain.focus, self.brain.focus_at = n["fact"]["text"], time.time()
                self.memory.raised(n["fact"])
            if n.get("check_in"):
                self.companion.delivered()
        return bool(said)

    def answer(self, text: str) -> None:
        self.companion.heard(text)
        try:
            self.brain.reply(text, self.ui.say)
        except BrainError as e:
            self.ui.trouble(str(e))


class TextUI:
    def speak_first(self, text):
        self.say(text)

    def say(self, text):
        print(f"Jarvis: {text}", flush=True)

    def status(self, text):
        print(f"  · {text}", flush=True)

    def trouble(self, text):
        self.say(text)

    def confirm(self, question, detail=""):
        if detail:
            print(f"\n{detail}\n")
        try:
            return input(f"Jarvis: {question} [y/N] ").strip().lower() in ("y", "yes")
        except EOFError:
            return False


class ScreenUI(TextUI):
    """Speaks, listens and shows everything in the window."""
    def __init__(self, voice, hub):
        self.voice, self.hub, self.first, self.lines = voice, hub, None, []

    def hearing_from_you(self, text):
        print(f"You: {text}", flush=True)
        self.hub.stopped, self.lines, self.first = False, [], time.time()
        self.hub.set(you=text, jarvis="", state="thinking")
        # A long silence feels broken, so say something if the answer is slow.
        self.waiting = threading.Timer(6, self.still_thinking)
        self.waiting.daemon = True
        self.waiting.start()

    def still_thinking(self):
        if self.first:
            self.voice.say("One moment.")
            if self.first:
                self.hub.set(state="thinking")

    def answered(self):
        self.waiting.cancel()
        self.first = None

    def say(self, text):
        super().say(text)
        if self.first:
            self.hub.timing("first words", time.time() - self.first)
            self.answered()
        self.lines.append(text)
        self.hub.set(jarvis=" ".join(self.lines[-4:]))
        self.voice.say(text)
        self.hub.set(state="thinking" if self.lines else "waiting")

    def speak_first(self, text):
        self.hub.stopped, self.lines = False, []
        self.hub.set(you="")
        self.say(text)

    def trouble(self, text):
        self.hub.problem(text)
        self.say(text)

    def status(self, text):
        super().status(text)
        self.hub.set(notice=text)

    def confirm(self, question, detail=""):
        if self.first:
            self.answered()
        if detail:
            print(f"\n{detail}\n")
        print(f"Jarvis: {question}", flush=True)
        self.hub.stopped = False
        self.hub.set(ask={"question": question, "detail": detail})
        try:
            return self.voice.confirm(question, 90 if detail else 20)
        finally:
            self.hub.set(ask=None, state="thinking")


def text_loop(j) -> None:
    busy = threading.Lock()  # never speak up in the middle of an answer

    def look_out():
        while True:
            with busy:
                if j.speak_up():
                    print("You: ", end="", flush=True)
            time.sleep(1)
    j.ui.say(j.greeting() + " Type to me, or type bye to stop.")
    j.start()
    threading.Thread(target=look_out, daemon=True).start()
    while True:
        try:
            text = input("You: ").strip()
        except EOFError:
            return
        if GOODBYE.fullmatch(text):
            j.ui.say("Goodbye. I'll be here when you need me.")
            return
        if text:
            with busy:
                j.answer(text)


def voice_loop(j, voice, hub) -> None:
    from .voice import strip_wake

    j.ui.speak_first(j.greeting() + " Say hi Jarvis when you need me.")
    j.start()
    while True:
        hub.set(state="waiting")
        why, what = voice.wait(j.speak_up)
        hub.stopped = False
        hub.set(notice="")
        if why == "text":
            text = what
        else:
            hub.set(state="listening", you="", jarvis="" if why != "spoke" else hub.shown["jarvis"])
            if why == "wake":  # "Hi Jarvis, what time is it?" in one breath, or "Hi Jarvis" and then a pause
                text = voice.listen(0.8, before=what)
                if not text:
                    j.ui.speak_first("Yes?")
                    hub.set(state="listening")
                    text = strip_wake(voice.listen(8))
            else:  # the sphere was clicked, or Jarvis spoke first
                text = strip_wake(voice.listen(j.cfg.follow_up_seconds + 4))
        while text:
            if GOODBYE.fullmatch(text):
                j.ui.speak_first("Goodbye. I'll be here when you need me.")
                return
            j.ui.hearing_from_you(text)
            try:
                j.answer(text)
            finally:
                j.ui.answered()
            hub.set(state="listening")
            text = strip_wake(voice.listen(j.cfg.follow_up_seconds))


BRAINS = {"smart": "qwen3.5:4b", "fast": "qwen3.5:2b"}


class Settings:
    """What the buttons in the window do."""
    CHOICES = {"wake_sensitivity": ("low", "normal", "high"), "check_ins": ("off", "rarely", "normal", "often"),
               "autonomy": ("careful", "balanced", "free")}

    def __init__(self, cfg, hub):
        self.cfg, self.hub, self.j, self.voice = cfg, hub, None, None
        self.fetching = False

    def __call__(self, what, value):
        cfg, hub = self.cfg, self.hub
        if what == "settings":
            return self.current()
        if what == "report":
            return hub.report(cfg)
        if what == "say":
            text = str(value or "").strip()[:2000]
            if text:
                hub.typed.append(text)
        elif what == "talk":
            hub.talk = True
        elif what == "stop":
            hub.stop()
        elif what == "decide":
            hub.decision = value is True
        elif what == "mute":
            hub.muted = value is True
            hub.set(muted=hub.muted)
        elif what in self.CHOICES:
            if value not in self.CHOICES[what]:
                raise ValueError(f"{what} can't be {value!r}")
            setattr(cfg, what, value)
            config.save(cfg)
            if what == "check_ins" and self.j:
                self.j.companion.reschedule()
        elif what == "voice":
            from .voice import installed_voices
            if value not in installed_voices():
                raise ValueError("That voice is not installed. Run setup again.")
            cfg.voice = value
            config.save(cfg)
            threading.Thread(target=self.try_voice, daemon=True).start()
        elif what == "microphone":
            cfg.microphone = str(value or "")
            config.save(cfg)
            if self.voice:
                self.voice.mic.reopen()
        elif what == "brain":
            if value not in BRAINS:
                raise ValueError("unknown brain")
            if not self.fetching:
                self.fetching = True
                threading.Thread(target=self.change_brain, args=(BRAINS[value],), daemon=True).start()
        elif what == "startup":
            if not startup.supported():
                raise ValueError("That only works on Windows for now.")
            startup.turn_on() if value is True else startup.turn_off()
        else:
            raise ValueError("unknown action")
        return self.current()

    def current(self) -> dict:
        from .voice import installed_voices, microphones
        try:
            mics = microphones()
        except Exception:
            mics = []
        cfg = self.cfg
        return {"voice": cfg.voice, "voices": installed_voices(), "microphone": cfg.microphone, "microphones": mics,
                "wake_sensitivity": cfg.wake_sensitivity, "check_ins": cfg.check_ins, "autonomy": cfg.autonomy,
                "brain": next((k for k, v in BRAINS.items() if v == cfg.model), "smart"),
                "startup": startup.is_on(), "can_startup": startup.supported()}

    def try_voice(self):
        try:
            self.voice.load_voice()
            if self.hub.shown["state"] in ("waiting", "listening"):
                self.hub.stopped = False
                self.voice.say("Hello. This is how I sound now.")
                self.hub.set(state="waiting")
        except Exception as e:
            self.hub.problem(f"Voice: {e}")

    def change_brain(self, model):
        try:
            client = self.j.brain.client
            if not any(m.model == model for m in client.list().models):
                shown = -1
                for p in client.pull(model, stream=True):
                    percent = int(100 * (p.completed or 0) / p.total) if p.total else shown
                    if percent != shown:
                        shown = percent
                        self.hub.set(notice=f"Downloading the new brain: {percent}%")
            if model != self.cfg.model:
                self.j.brain.let_go()
                self.cfg.model = model
                config.save(self.cfg)
                self.hub.set(notice="Getting the new brain ready")
                self.j.brain.get_ready()
            self.hub.set(notice="The new brain is ready")
        except Exception as e:
            self.hub.problem(f"Could not change the brain: {e}")
        finally:
            self.fetching = False


def awake(cfg, ui) -> Jarvis:
    j = Jarvis(cfg, ui)
    threading.Thread(target=j.brain.wake_up, daemon=True).start()
    threading.Thread(target=j.tools.app_names, daemon=True).start()
    return j


def run_with_window(cfg, starting_with_windows) -> None:
    from .hub import Hub
    from .ui import Window, open_window
    from .voice import Microphone, NoMicrophone, Speaker, Voice
    hub = Hub()
    settings = Settings(cfg, hub)
    open_window(Window(hub, settings).url)
    try:  # keep hearing "Hi Jarvis" while the brain keeps the processor busy
        import psutil
        psutil.Process().nice(psutil.ABOVE_NORMAL_PRIORITY_CLASS if sys.platform == "win32" else 0)
    except Exception:
        pass
    mic = None
    for tries_left in range(5 if starting_with_windows else 0, -1, -1):
        try:  # just after Windows starts, the microphone may not be ready yet
            mic = Microphone(cfg, hub)
            break
        except Exception as e:
            if tries_left:
                time.sleep(6)
            else:
                hub.set(mic=False)
                hub.problem(f"No microphone: {e}. You can still type.")
    voice = Voice(cfg, mic or NoMicrophone(), Speaker(), hub)
    j = awake(cfg, ScreenUI(voice, hub))
    settings.j, settings.voice = j, voice
    try:
        voice_loop(j, voice, hub)
    finally:
        hub.set(state="off")
        j.brain.let_go()
        time.sleep(0.5)


def main() -> None:
    ap = argparse.ArgumentParser(prog="jarvis")
    ap.add_argument("--text", action="store_true", help="type in this window instead of talking")
    ap.add_argument("--startup", action="store_true", help=argparse.SUPPRESS)  # started by Windows
    args = ap.parse_args()
    for s in (sys.stdout, sys.stdin):
        s.reconfigure(encoding="utf-8", errors="replace")
    cfg = config.load()
    config.HOME.mkdir(parents=True, exist_ok=True)
    only_one = socket.socket()
    try:
        only_one.bind(("127.0.0.1", 47653))
    except OSError:
        print("Jarvis is already running. Opening its window.")
        url = config.read_json(config.HOME / "window.json", {}).get("url")
        if url and not args.startup:
            from .ui import open_window
            open_window(url)
        return
    if startup.is_on():
        startup.turn_on()  # keeps pointing at this folder after an update
    try:
        if args.text:
            text_loop(awake(cfg, TextUI()))
        else:
            run_with_window(cfg, args.startup)
    except KeyboardInterrupt:
        print("\nJarvis stopped.")


if __name__ == "__main__":
    main()
