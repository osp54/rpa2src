"""Smoke test for a built rpa2src binary: `python packaging/smoke.py path/to/rpa2src`.

Needs rpa2src importable (to build the test game) and runs from the repository root. It
checks what a frozen build can get wrong: package data (the injector template), lazily
imported modules, and worker processes started from the executable.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

from rpa2src.formats import rpa

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests" / "data" / "rpyc" / "8.6.2"


def run(binary: Path, *args: str, expect: int = 0) -> str:
    proc = subprocess.run([str(binary), *args], capture_output=True, text=True,
                          encoding="utf-8", timeout=600)
    if proc.returncode != expect:
        sys.exit(f"`rpa2src {' '.join(args)}` exited {proc.returncode}, expected {expect}\n"
                 f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}")
    return proc.stdout


def build_game(root: Path) -> Path:
    (root / "renpy").mkdir(parents=True)
    (root / "renpy" / "__init__.py").write_text("version_tuple = (8, 6, 2, vc_version)\n")
    (root / "lib" / "py3-linux-x86_64").mkdir(parents=True)
    game = root / "game"
    game.mkdir()
    files = {p.name: p.read_bytes() for p in FIXTURES.glob("*.rpyc")}
    files["images/bg.png"] = b"\x89PNG\r\n\x1a\n" + b"\0" * 64
    (game / "scripts.rpa").write_bytes(rpa.write_archive(files))
    return root


def main() -> None:
    binary = Path(sys.argv[1]).resolve()
    print(run(binary, "--version").strip())
    with tempfile.TemporaryDirectory() as tmp:
        game = build_game(Path(tmp) / "Smoke-1.0-pc")
        info = json.loads(run(binary, "inspect", str(game), "--json"))
        assert info["renpy"]["version"] == "8.6.2", info["renpy"]
        out = Path(tmp) / "project"
        run(binary, "-j", "2", "-q", "convert", str(game), "-o", str(out))
        script = (out / "game" / "script.rpy").read_text("utf-8")
        assert "label start:" in script, script[:500]
        assert (out / "game" / "images" / "bg.png").exists()
        # the injector template is package data; --no-launch waits for a dump: exit 5
        run(binary, "-q", "inject", str(game), "--no-launch", "--yes", "--timeout", "0.5",
            "-o", str(Path(tmp) / "dump"), expect=5)
        assert not list((game / "game").glob("zzz_rpa2src*")), "injector left behind"
        assert json.loads(run(binary, "plugins", "--json"))["plugins"] == []
    print("smoke test passed")


if __name__ == "__main__":
    main()
