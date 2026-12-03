from __future__ import annotations

import json
from pathlib import Path

import pytest

from rpa2src.cli.main import main


def run(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, str, str]:
    code = main(list(argv))
    out, err = capsys.readouterr()
    return code, out, err


def test_inspect_json(game_root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, out, _ = run(capsys, "inspect", str(game_root), "--json")
    assert code == 0
    info = json.loads(out)
    assert info["renpy"]["version"] == "7.4.11"
    assert info["scripts"] == {"rpyc": 2}
    assert info["translations"] == ["russian"]
    assert {a["format"] for a in info["archives"]} == {"RPA-3.0", "RPA-2.0", "RPA-1.0"}


def test_inspect_human(game_root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, out, _ = run(capsys, "inspect", str(game_root))
    assert code == 0 and "7.4.11" in out and "RPA-3.0" in out


def test_ls_and_cat(game_root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, out, _ = run(capsys, "ls", str(game_root), "--kind", "image")
    assert code == 0
    assert out.splitlines() == ["gui/textbox.png", "images/bg park.png", "Images/Eileen.PNG"]
    code, out, _ = run(capsys, "ls", str(game_root), "-l", "--shadowed", "--include", "gui/*")
    assert "shadowed by dir:game" in out
    code, _, err = run(capsys, "cat", str(game_root), "nope.png")
    assert code == 1 and "VFS001" in err


def test_extract(game_root: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = tmp_path / "out"
    code, _, _ = run(capsys, "extract", str(game_root), "-o", str(out), "--exclude", "saves/**")
    assert code == 0
    assert (out / "images" / "bg park.png").read_bytes().endswith(b"ZZWINS")
    assert (out / "gui" / "textbox.png").read_bytes().endswith(b"LOOSE")
    assert not (out / "saves").exists()
    manifest = json.loads((out / ".rpa2src" / "manifest.json").read_text())
    assert manifest["schema"] == "rpa2src.extract/1"
    # second run refuses, resume works, overwrite works
    code, _, err = run(capsys, "extract", str(game_root), "-o", str(out))
    assert code == 1 and "IN022" in err
    assert run(capsys, "extract", str(game_root), "-o", str(out), "--resume")[0] == 0
    args = ("extract", str(game_root), "-o", str(out))
    assert run(capsys, *args, "--if-exists", "overwrite")[0] == 0


def test_extract_per_archive_json(game_root: Path, tmp_path: Path,
                                  capsys: pytest.CaptureFixture[str]) -> None:
    out = tmp_path / "pa"
    code, stdout, _ = run(capsys, "--json", "extract", str(game_root), "-o", str(out),
                          "--layout", "per-archive", "--kind", "image")
    assert code == 0
    events = [json.loads(line) for line in stdout.splitlines()]
    assert events[-1]["type"] == "summary" and events[-1]["status"] == "ok"
    assert (out / "archive.rpa" / "images" / "bg park.png").read_bytes().endswith(b"PARK")
    assert (out / "zz.rpa" / "images" / "bg park.png").read_bytes().endswith(b"ZZWINS")


def test_output_inside_input_refused(game_root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, _, err = run(capsys, "extract", str(game_root), "-o", str(game_root / "x"))
    assert code == 1 and "IN020" in err


def test_default_command_routing(game_root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, _, err = run(capsys, "-j", "2", str(game_root))
    assert code == 2 and "convert" in err
