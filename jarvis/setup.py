"""First-time setup: speech files, Ollama and the language model. Safe to run again."""
import argparse
import hashlib
import shutil
import subprocess
import sys
import tarfile
import time
import urllib.request

import ollama

from . import config, startup

BASE = "https://github.com/k2-fsa/sherpa-onnx/releases/download/"
FILES = [  # (address, sha256, what it is)
    ("asr-models/silero_vad.onnx", "9e2449e1087496d8d4caba907f23e0bd3f78d91fa552479bb9c23ac09cbb1fd6", "speech detector"),
    ("kws-models/sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01.tar.bz2",
     "f170013b4716e41b62b9bfd809687c207cef798ef9bc6534d524e17af9b6561a", "wake word"),
    ("tts-models/vits-piper-en_GB-alan-medium.tar.bz2",
     "a48d4017da0f77668b27bed63fe6e04dd64c6397e1fadad4f460efb0ef7c9012", "male voice, British"),
    ("tts-models/vits-piper-en_GB-jenny_dioco-medium.tar.bz2",
     "a0888024569bafbefc05a4b48ddf8419d8dbbf3205f4af37cf7c6f1a87cc20c5", "female voice, British"),
    ("tts-models/vits-piper-en_US-hfc_female-medium.tar.bz2",
     "3fffdceb0c65bd9415a085d09c3cb88cc82f9d74a6ca453f8ce7fc5eaee81ff8", "female voice, American"),
    ("asr-models/sherpa-onnx-whisper-base.en.tar.bz2",
     "475bc7052ce299c007f6d5d5407ba8601f819a2867f6eecee510ed17df581542", "speech recognition"),
]


def yes(question: str) -> bool:
    try:
        return input(f"{question} [Y/n] ").strip().lower() in ("", "y", "yes")
    except EOFError:
        return False


def fetch_speech_files() -> None:
    folder = config.HOME / "models"
    folder.mkdir(parents=True, exist_ok=True)
    for address, sha, label in FILES:
        name = address.split("/")[-1]
        if (folder / name.removesuffix(".tar.bz2")).exists():
            print(f"✓ {label}")
            continue
        part, digest = folder / (name + ".part"), hashlib.sha256()
        with urllib.request.urlopen(BASE + address, timeout=60) as r, part.open("wb") as f:
            size, done = int(r.headers.get("Content-Length") or 0), 0
            while data := r.read(1 << 20):
                f.write(data)
                digest.update(data)
                done += len(data)
                print(f"\r  {label}: {done / 1e6:.0f} of {size / 1e6:.0f} MB", end="", flush=True)
        if digest.hexdigest() != sha:
            part.unlink()
            raise SystemExit(f"\nThe {label} download is damaged or was changed. Please run setup again.")
        if name.endswith(".tar.bz2"):
            tmp = folder / "unpacking"
            shutil.rmtree(tmp, ignore_errors=True)
            with tarfile.open(part) as t:
                t.extractall(tmp, filter="data")
            inner = name.removesuffix(".tar.bz2")
            (tmp / inner).rename(folder / inner)
            tmp.rmdir()
            part.unlink()
        else:
            part.replace(folder / name)
        print(f"\r✓ {label}" + " " * 40)


def ensure_ollama(client) -> bool:
    try:
        client.list()
        return True
    except Exception:
        pass
    if shutil.which("ollama"):
        print("Ollama is installed but not running. Start it (open the Ollama app, or run: ollama serve), then run setup again.")
        return False
    print("\nJarvis's brain runs in Ollama, a free program from https://ollama.com")
    command = (["powershell", "-NoProfile", "-Command", "irm https://ollama.com/install.ps1 | iex"] if sys.platform == "win32"
               else ["sh", "-c", "curl -fsSL https://ollama.com/install.sh | sh"])
    print("The official install command is:  " + command[-1])
    if yes("Run it now?"):
        subprocess.run(command)
        for _ in range(30):  # it takes a moment to start
            try:
                client.list()
                return True
            except Exception:
                time.sleep(1)
        print("Ollama is not answering yet. Open the Ollama app, then run setup again.")
    return False


def pull(client, model: str) -> None:
    if any(m.model in (model, model + ":latest") for m in client.list().models):
        print(f"✓ language model {model}")
        return
    for p in client.pull(model, stream=True):
        if p.total:
            print(f"\r  language model: {(p.completed or 0) / 1e9:.1f} of {p.total / 1e9:.1f} GB", end="", flush=True)
    print(f"\r✓ language model {model}" + " " * 30)


def main() -> None:
    ap = argparse.ArgumentParser(prog="jarvis.setup")
    ap.add_argument("--model", help="an Ollama model name")
    args = ap.parse_args()
    for s in (sys.stdout, sys.stdin):
        s.reconfigure(encoding="utf-8", errors="replace")
    cfg = config.load()
    if args.model:
        cfg.model = args.model
    if not cfg.your_name:
        try:
            cfg.your_name = input("What should Jarvis call you? ").strip()
        except EOFError:
            pass
    config.save(cfg)
    fetch_speech_files()
    client = ollama.Client(host=cfg.ollama_host)
    if not ensure_ollama(client):
        raise SystemExit(1)
    pull(client, cfg.model)
    if startup.supported() and not startup.is_on() and yes("Should Jarvis start by itself when you turn on the PC?"):
        startup.turn_on()
    print("\nAll set. After this, Jarvis works without internet.")


if __name__ == "__main__":
    main()
