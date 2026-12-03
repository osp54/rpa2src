"""Stands in for a Ren'Py game in injection tests: does what the payload would do.

Behaviour is chosen with FAKE_GAME_MODE: ok (default), crash, hang, failed.
It also leaves the side effects a real launch leaves (log.txt, game/saves/).
"""

import json
import os
import sys
import time
from pathlib import Path

root = Path.cwd()
game = root / "game"
mode = os.environ.get("FAKE_GAME_MODE", "ok")

(root / "log.txt").write_text("fake game log\n")
(game / "saves").mkdir(exist_ok=True)

injector = (game / "zzz_rpa2src_inject.rpy").read_text("utf-8")
line = next(x for x in injector.splitlines() if x.startswith("# Dump folder: "))
dump = Path(line[len("# Dump folder: "):])

if mode == "crash":
    (root / "traceback.txt").write_text("Exception: the fake game crashed during init\n")
    sys.exit(1)
if mode == "hang":
    time.sleep(600)
if mode == "failed":
    (dump / "FAILED").write_text("Traceback: payload exploded\n")
    sys.exit(0)

request = json.loads((dump / "request.json").read_text("utf-8"))
events = (dump / "progress.ndjson").open("a")
scripts_src = Path(os.environ["FAKE_GAME_SCRIPTS"])
manifest = {"schema": "rpa2src.dump/1", "renpy": "8.6.2", "python": "3.12.0",
            "scripts": [], "files": [], "errors": []}
for p in sorted(scripts_src.glob("*.rpyc")):
    (dump / "scripts").mkdir(exist_ok=True)
    (dump / "scripts" / p.name).write_bytes(p.read_bytes())
    manifest["scripts"].append({"name": p.name, "slot": 1})
    events.write(json.dumps({"type": "item", "stage": "scripts", "name": p.name}) + "\n")
for name in request.get("files", []):
    target = dump / "files" / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"\x89PNG\r\n\x1a\nDECRYPTED " + name.encode())
    manifest["files"].append({"name": name, "size": target.stat().st_size})
manifest["errors"].append({"name": "broken.png", "error": "Traceback\nIOError: no such file"})
(dump / "manifest.json").write_text(json.dumps(manifest))
(dump / "DONE").write_text("ok\n")
events.close()
