"""Settings and storage. Everything Jarvis keeps lives in one folder: ~/.jarvis"""
import json
import os
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

HOME = Path(os.environ.get("JARVIS_HOME", Path.home() / ".jarvis"))


@dataclass
class Config:
    your_name: str = ""
    model: str = "qwen3.5:4b"
    ollama_host: str = "http://127.0.0.1:11434"
    context_tokens: int = 4096
    # careful  = ask before every action
    # balanced = ask before risky actions, and before acting on text from the web, files or screen
    # free     = ask only before risky actions
    autonomy: str = "balanced"
    voice_speed: float = 1.0
    wake_sensitivity: str = "normal"  # low, normal or high; high wakes more easily, sometimes by mistake
    voice: str = "alan"  # see VOICES in voice.py
    microphone: str = ""  # part of its name; empty means the Windows default
    settings_version: int = 4
    follow_up_seconds: float = 6.0  # keep listening this long after an answer
    end_of_speech_seconds: float = 0.7
    check_ins: str = "normal"  # how often Jarvis starts a chat: off, rarely, normal or often
    # During quiet hours Jarvis only speaks up for reminders and a nearly empty battery.
    quiet_from_hour: int = 23
    quiet_to_hour: int = 7
    break_reminder_minutes: int = 120  # 0 turns it off
    ignore: list = field(default_factory=list)  # any of: battery, disk, memory, downloads, break


def load() -> Config:
    path = HOME / "config.json"
    cfg = Config()
    if path.exists():
        data = json.loads(path.read_text("utf-8"))
        if data.get("settings_version", 0) < 4:  # these were too slow or changed meaning in version 4
            for old in ("context_tokens", "end_of_speech_seconds", "wake_sensitivity"):
                data.pop(old, None)
        for f in fields(Config):
            if f.name in data:
                setattr(cfg, f.name, data[f.name])
    if cfg.autonomy not in ("careful", "balanced", "free"):
        raise SystemExit(f"config.json: autonomy must be careful, balanced or free, not {cfg.autonomy!r}")
    return cfg


def save(cfg: Config) -> None:
    write_json(HOME / "config.json", asdict(cfg))


def read_json(path: Path, default):
    return json.loads(path.read_text("utf-8")) if path.exists() else default


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), "utf-8")
    tmp.replace(path)
