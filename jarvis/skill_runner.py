"""Runs one skill file in its own process: python -I skill_runner.py run|test FILE  (arguments as JSON on stdin)"""
import json
import runpy
import sys

mode, path = sys.argv[1:3]
sys.stdout.reconfigure(encoding="utf-8")
sys.stdin.reconfigure(encoding="utf-8")
args = json.load(sys.stdin)
skill = runpy.run_path(path)
if mode == "test":
    skill["test"]()
else:
    result = skill["run"](**args)
    if result is not None:
        print(result)
