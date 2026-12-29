"""Self-programming. Jarvis writes a skill as a Python file, tests it, and keeps it once you approve.

A skill always runs in a separate process with a time limit. That contains crashes and
endless loops. It is NOT a security sandbox: a skill that uses files, the network or other
programs has the same access to the computer as you do, so Jarvis shows you the code first.
"""
import ast
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

from .config import HOME, read_json, write_json

SKILL_DIR = HOME / "skills"
INDEX = HOME / "skills.json"
RUNNER = Path(__file__).with_name("skill_runner.py")
ATTEMPTS = 4

SAFE_MODULES = {
    "math", "random", "datetime", "time", "json", "re", "string", "statistics", "itertools",
    "functools", "collections", "collections.abc", "decimal", "fractions", "textwrap", "calendar",
    "unicodedata", "heapq", "bisect", "colorsys", "zoneinfo",
}
RISKY_NAMES = {
    "open", "eval", "exec", "compile", "getattr", "setattr", "delattr", "globals", "locals",
    "vars", "input", "breakpoint", "help", "exit", "quit",
}

WRITE_PROMPT = """You write skills for a personal assistant. A skill is one Python file with exactly these parts:

SKILL = {"description": "what it does, one sentence", "parameters": {"amount": "what this value is"}}

def run(amount):
    ...
    return "a short sentence with the result"

def test():
    assert ... # call run() with example values and check the result

Rules:
- SKILL must be a plain literal. Its parameters must match the arguments of run().
- Arguments can arrive as text, so convert them (for example float(amount)).
- Use only the Python standard library. No input(). Do not call run() or test() yourself.
- Avoid files, network and other programs unless the request needs them.
- test() must be quick, and must not change files, send anything or use the network.
Reply with one ```python code block and nothing else."""


class SkillError(Exception):
    pass


def extract_code(reply: str) -> str:
    blocks = re.findall(r"```(?:python|py)?[ \t]*\n(.*?)```", reply, re.S)
    return (max(blocks, key=len) if blocks else reply).strip() + "\n"


def inspect(code: str) -> tuple[dict, list[str]]:
    """Check the shape of a skill. Returns its SKILL info and the powers it uses (empty = harmless)."""
    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        raise SkillError(f"SyntaxError: {e}") from e
    info, funcs = None, {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "SKILL" for t in node.targets):
            try:
                info = ast.literal_eval(node.value)
            except ValueError as e:
                raise SkillError("SKILL must be a plain literal dictionary") from e
        elif isinstance(node, ast.FunctionDef):
            funcs[node.name] = node
    if not isinstance(info, dict) or not isinstance(info.get("description"), str) or not isinstance(info.get("parameters"), dict):
        raise SkillError('missing SKILL = {"description": "...", "parameters": {...}}')
    if "run" not in funcs or "test" not in funcs:
        raise SkillError("the file must define both run() and test()")
    args = funcs["run"].args
    names = {a.arg for a in args.posonlyargs + args.args + args.kwonlyargs}
    if names != set(info["parameters"]):
        raise SkillError(f"run() takes {sorted(names)} but SKILL lists {sorted(info['parameters'])}")

    powers = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            powers |= {f"imports {a.name}" for a in node.names if a.name not in SAFE_MODULES}
        elif isinstance(node, ast.ImportFrom):
            if node.level or node.module not in SAFE_MODULES:
                powers.add(f"imports {node.module}")
            for a in node.names:
                if a.name == "*" or a.name.startswith("_") or _is_unsafe_module(a.name):
                    powers.add(f"imports {node.module}.{a.name}")
        elif isinstance(node, ast.Name) and (node.id in RISKY_NAMES or (node.id.startswith("__") and node.id != "__name__")):
            powers.add(f"uses {node.id}")
        elif isinstance(node, ast.Attribute):
            # Modules expose other modules (statistics.sys), so those count as powers too.
            if node.attr.startswith("_") or _is_unsafe_module(node.attr) or node.attr in RISKY_NAMES - {"compile"}:
                powers.add(f"uses .{node.attr}")
    return info, sorted(powers)


def _is_unsafe_module(name: str) -> bool:
    return name in sys.stdlib_module_names and name not in SAFE_MODULES


def execute(path: Path, mode: str, args: dict | None = None, timeout: int = 60) -> str:
    try:
        p = subprocess.run([sys.executable, "-I", str(RUNNER), mode, str(path)], input=json.dumps(args or {}),
                           capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=timeout, cwd=str(Path.home()))
    except subprocess.TimeoutExpired as e:
        raise SkillError(f"took longer than {timeout} seconds, so it was stopped") from e
    if p.returncode:
        raise SkillError((p.stderr or p.stdout).strip()[-1500:] or f"stopped with code {p.returncode}")
    return p.stdout.strip()[-4000:]


class Skills:
    def __init__(self):
        self.index = read_json(INDEX, {})

    def load(self) -> dict[str, dict]:
        """Approved skills whose file is still exactly what you approved."""
        found = {}
        for name, entry in self.index.items():
            path = SKILL_DIR / f"{name}.py"
            if path.exists() and hashlib.sha256(path.read_bytes()).hexdigest() == entry["sha256"]:
                found[name] = entry
        return found

    def run(self, name: str, args: dict) -> str:
        if name not in self.load():
            raise SkillError(f"{name} is missing or was changed after you approved it. Ask me to write it again.")
        return execute(SKILL_DIR / f"{name}.py", "run", args) or "Done."

    def create(self, name: str, request: str, think, approve, tell) -> str:
        """think(messages) -> model reply; approve(question, detail) -> bool; tell(text) shows progress."""
        name = re.sub(r"\W+", "_", name.lower()).strip("_")[:40]
        if not name or not name[0].isalpha():
            raise SkillError("a skill needs a name that starts with a letter")
        final, draft = SKILL_DIR / f"{name}.py", HOME / "drafts" / f"{name}.py"
        ask = f"Skill name: {name}\nRequest: {request}"
        if final.exists():
            ask += f"\nImprove this existing version:\n```python\n{final.read_text('utf-8')}```"
        messages = [{"role": "system", "content": WRITE_PROMPT}, {"role": "user", "content": ask}]
        draft.parent.mkdir(parents=True, exist_ok=True)
        problem = ""
        for attempt in range(1, ATTEMPTS + 1):
            tell(f"Writing {name}, attempt {attempt}")
            reply = think(messages)
            code = extract_code(reply)
            try:
                info, powers = inspect(code)
                # Code that can touch the computer is never run, even as a test, before you say yes.
                if powers and not approve(
                        f"The {name} skill can reach beyond simple calculations. May I test it?",
                        "It " + ", ".join(powers) + "\n\n" + code):
                    return "The user said no to testing this skill. It was not saved."
                draft.write_text(code, "utf-8", newline="\n")
                execute(draft, "test", timeout=30)
            except SkillError as e:
                problem = str(e)
                tell(f"That version failed: {problem.splitlines()[-1]}")
                messages += [{"role": "assistant", "content": reply},
                             {"role": "user", "content": f"That failed:\n{problem}\nFix it and reply with the whole file."}]
                continue
            if not approve(f"I wrote and tested a new skill called {name}. Shall I keep it?", code):
                return "The user chose not to keep the skill."
            SKILL_DIR.mkdir(parents=True, exist_ok=True)
            draft.replace(final)
            self.index[name] = {**info, "powers": powers, "sha256": hashlib.sha256(final.read_bytes()).hexdigest()}
            write_json(INDEX, self.index)
            return f"Skill {name} is saved and ready to use. It takes: {info['parameters'] or 'nothing'}"
        raise SkillError(f"could not get {name} working in {ATTEMPTS} attempts. Last problem: {problem}")

    def delete(self, name: str) -> str:
        if self.index.pop(name, None) is None:
            return f"There is no skill called {name}."
        (SKILL_DIR / f"{name}.py").unlink(missing_ok=True)
        write_json(INDEX, self.index)
        return f"Skill {name} is deleted."
