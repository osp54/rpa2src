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
    code, _, err = run(capsys, "extract", str(game_root), "-o", str(out), "--exclude", "saves/**")
    assert code == 0, err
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


def test_default_command_routing() -> None:
    from rpa2src.cli.main import _route_default

    assert _route_default(["-j", "2", "game"]) == (["-j", "2", "convert", "game"], "convert")
    assert _route_default(["ls", "game"]) == (["ls", "game"], "ls")
    assert _route_default(["--json"]) == (["--json"], None)


def test_convert_cli(game_root: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = tmp_path / "proj"
    code, stdout, _ = run(capsys, "convert", str(game_root), "-o", str(out),
                          "--scripts", "keep-rpyc", "--dry-run", "--json")
    assert code == 0 and not out.exists()
    plan = json.loads(stdout.splitlines()[-1])
    assert plan["type"] == "plan" and plan["v"] == 1
    assert {"job": "keep-rpyc", "logical": "script.rpyc"} in plan["jobs"]

    code, stdout, err = run(capsys, "convert", str(game_root), "-o", str(out),
                            "--scripts", "keep-rpyc", "--json")
    assert code == 0, stdout + err
    events = [json.loads(line) for line in stdout.splitlines()]
    summary = events[-1]
    assert summary["type"] == "summary" and summary["status"] == "ok"
    diags = {e["code"] for e in events if e["type"] == "diag"}
    assert "VFS003" not in diags  # nothing renamed in this game
    assert (out / "game" / "script.rpyc").exists()

    # existing output without --if-exists → usage-level error, nothing touched
    code, _, err = run(capsys, "convert", str(game_root), "-o", str(out), "--scripts", "keep-rpyc")
    assert code == 1 and "IN02" in err


def test_decompile_cli_prescans_screen_statements(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    data = Path(__file__).parent.parent / "data" / "rpyc" / "8.6.2"
    # screens.rpyc uses a statement registered in 00meter.rpyc, found by the pre-scan
    code, out, _ = run(capsys, "decompile", str(data / "screens.rpyc"), "--stdout")
    assert code == 0 and "meter value points" in out

    code, _, _ = run(capsys, "decompile", str(data), "-o", str(tmp_path / "out"))
    assert code == 0
    assert (tmp_path / "out" / "tl" / "french" / "script.rpy").exists()

    code, out, _ = run(capsys, "ast", str(data / "options.rpyc"))
    assert code == 0 and "renpy.ast.Init" in out


def test_extract_per_archive_same_names(game_root: Path, tmp_path: Path,
                                        capsys: pytest.CaptureFixture[str]) -> None:
    """Two archives called data.rpa each get a folder; nothing is lost as a collision."""
    from rpa2src.formats import rpa
    from rpa2src.pipeline.extract import _source_dirs
    from rpa2src.vfs.entry import Entry, LooseFile

    for d in ("a", "b"):
        (game_root / "game" / d).mkdir()
        (game_root / "game" / d / "data.rpa").write_bytes(
            rpa.write_archive({"x.txt": d.encode()}))
    out = tmp_path / "out"
    code, _, _ = run(capsys, "extract", str(game_root), "-o", str(out),
                     "--layout", "per-archive", "--include", "x.txt")
    assert code == 0
    assert (out / "a" / "data.rpa" / "x.txt").read_bytes() == b"a"
    assert (out / "b" / "data.rpa" / "x.txt").read_bytes() == b"b"

    def entry(source: str) -> Entry:
        return Entry("x", "x", 0, LooseFile(Path("x")), source)

    assert _source_dirs([entry("rpa:data.rpa"), entry("rpa:data.rpa"),
                         entry("rpa:other/data.rpa"), entry("rpa:game/scripts.rpa"),
                         entry("dir:game")]) == {
        "rpa:data.rpa": "data.rpa", "rpa:other/data.rpa": "other/data.rpa",
        "rpa:game/scripts.rpa": "scripts.rpa"}
