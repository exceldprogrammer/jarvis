"""Starting Jarvis when Windows starts, by putting one small file in your Startup folder.
Delete that file, or tell Jarvis to stop doing it, and it is off."""
import os
import sys
from pathlib import Path

FOLDER = Path(__file__).resolve().parents[1]


def supported() -> bool:
    return sys.platform == "win32"


def file() -> Path:
    return Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs/Startup/Jarvis.bat"


def is_on() -> bool:
    return supported() and file().exists()


def turn_on() -> None:
    target = str(FOLDER / "start_windows.bat").replace("%", "%%")
    file().parent.mkdir(parents=True, exist_ok=True)
    file().write_text(f'@echo off\nchcp 65001 >nul\nstart "Jarvis" /min "{target}" --startup\n', "utf-8", newline="\r\n")


def turn_off() -> None:
    file().unlink(missing_ok=True)
