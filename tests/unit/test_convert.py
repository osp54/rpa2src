"""Convert pipeline tests that do not depend on the decompiler."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from rpa2src.api import open_game
from rpa2src.errors import InputError
from rpa2src.pipeline.convert import ConvertOptions, convert


def _manifest(out: Path) -> dict:  # type: ignore[type-arg]
    return json.loads((out / ".rpa2src" / "manifest.json").read_text())


def test_keep_rpyc(game_root: Path, tmp_path: Path) -> None:
    (game_root / "game" / "script.rpy").write_text("label start:\n    return\n")
    out = tmp_path / "proj"
    res = convert(open_game(game_root), ConvertOptions(out, scripts="keep-rpyc", jobs=2))
    assert res.status == "ok", [d.format() for d in res.diagnostics]

    g = out / "game"
    # loose beats archive; zz.rpa beats archive.rpa
    assert (g / "gui/textbox.png").read_bytes().endswith(b"LOOSE")
    assert (g / "images/bg park.png").read_bytes().endswith(b"ZZWINS")
    assert (g / "old/two.txt").read_bytes() == b"PFX:OLDDATA-2"
    assert (g / "script.rpyc").read_bytes() == b"RENPY RPC2fake"
    assert (g / "script.rpy").read_text().startswith("label start")
    assert (g / "script_version.txt").exists()
    # personal data and archives never land in the project
    assert not (g / "saves").exists()
    assert not list(g.rglob("*.rpa")) and not list(g.rglob("*.rpi"))

    m = _manifest(out)
    assert m["schema"] == "rpa2src.manifest/1"
    assert m["input"]["renpy"]["version"] == "7.4.11"
    kinds = {f["path"]: f["kind"] for f in m["files"]}
    assert kinds["game/script.rpyc"] == "compiled"
    assert kinds["game/script.rpy"] == "original-source"
    assert {"logical": "saves/1-1-LT1.save", "reason": "personal-data"} in m["skipped"]
    assert any(s["logical"] == "images/bg park.png" for s in m["shadowed"])
    gitignore = (out / ".gitignore").read_text()
    assert "!game/script.rpyc" in gitignore and "!old-game/**" in gitignore
    assert (out / ".rpa2src" / "report.md").exists()


def test_skip_scripts_and_selectors(game_root: Path, tmp_path: Path) -> None:
    from rpa2src.pipeline.select import Selector

    out = tmp_path / "proj"
    opts = ConvertOptions(out, scripts="skip", selector=Selector(include=["images/**"]))
    res = convert(open_game(game_root), opts)
    written = sorted(f["path"] for f in res.files)
    assert written == ["game/Images/Eileen.PNG", "game/images/bg park.png"]
    reasons = {s["logical"]: s["reason"] for s in res.skipped}
    assert reasons["script.rpyc"] == "not-selected"
    assert reasons["audio/theme.ogg"] == "not-selected"

    res = convert(open_game(game_root), ConvertOptions(tmp_path / "p2", scripts="skip"))
    reasons = {s["logical"]: s["reason"] for s in res.skipped}
    assert reasons["script.rpyc"] == "scripts-skipped"
    assert not any(f["path"].endswith(".rpyc") for f in res.files)


def test_dry_run_writes_nothing(game_root: Path, tmp_path: Path) -> None:
    out = tmp_path / "proj"
    res = convert(open_game(game_root), ConvertOptions(out, scripts="keep-rpyc", dry_run=True))
    assert not out.exists()
    jobs = {(p["job"], p["logical"]) for p in res.plan}
    assert ("extract", "audio/theme.ogg") in jobs
    assert ("keep-rpyc", "script.rpyc") in jobs


def test_if_exists(game_root: Path, tmp_path: Path) -> None:
    out = tmp_path / "proj"
    game = open_game(game_root)
    convert(game, ConvertOptions(out, scripts="keep-rpyc"))
    with pytest.raises(InputError):
        convert(game, ConvertOptions(out, scripts="keep-rpyc"))
    res = convert(game, ConvertOptions(out, scripts="keep-rpyc", if_exists="overwrite"))
    assert res.status == "ok"

    other = tmp_path / "not-ours"
    other.mkdir()
    (other / "precious.txt").write_text("x")
    with pytest.raises(InputError):
        convert(game, ConvertOptions(other, scripts="keep-rpyc", if_exists="overwrite"))
    assert (other / "precious.txt").exists()


def test_reproducible_manifest(game_root: Path, tmp_path: Path) -> None:
    game = open_game(game_root)
    a, b = tmp_path / "a", tmp_path / "b"
    for out in (a, b):
        convert(game, ConvertOptions(out, scripts="keep-rpyc", reproducible=True, jobs=3))
    manifests = [(d / ".rpa2src/manifest.json").read_bytes() for d in (a, b)]
    assert manifests[0] == manifests[1]
    assert "generated_at" not in _manifest(a)


def test_unsupported_version(make_game, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    root = make_game(version="6.17.0")
    with pytest.raises(InputError) as ei:
        convert(open_game(root), ConvertOptions(tmp_path / "out", scripts="keep-rpyc"))
    assert ei.value.code == "VER010"


DATA = Path(__file__).parent.parent / "data" / "rpyc" / "8.6.2"


def _nonblank(text: str) -> list[str]:
    return [line.rstrip() for line in text.splitlines() if line.strip()]


def test_decompile_real_scripts_in_process_pool(tmp_path: Path) -> None:
    """Real 8.6.2 .rpyc files, packed into an archive, through a real process pool."""
    from rpa2src.formats import rpa

    root = tmp_path / "Real-pc"
    (root / "renpy").mkdir(parents=True)
    (root / "renpy" / "vc_version.py").write_text("version = '8.6.2.26112614'\n")
    game = root / "game"
    game.mkdir()
    files = {p.relative_to(DATA).as_posix(): p.read_bytes() for p in DATA.rglob("*.rpyc")}
    (game / "scripts.rpa").write_bytes(rpa.write_archive(files))
    # a shipped source that matches its .rpyc is used verbatim
    (game / "options.rpy").write_bytes((DATA / "options.rpy").read_bytes())

    out = tmp_path / "proj"
    res = convert(open_game(root), ConvertOptions(out, jobs=2))
    assert res.status == "ok", [d.format() for d in res.diagnostics]
    kinds = {f["path"]: f["kind"] for f in res.files}
    assert kinds["game/options.rpy"] == "original-source"
    assert kinds["game/script.rpy"] == "decompiled"
    assert kinds["game/tl/french/script.rpy"] == "decompiled"
    assert (out / "game/options.rpy").read_bytes() == (DATA / "options.rpy").read_bytes()
    # the pool path yields exactly what an in-process decompile does
    from rpa2src.decompiler import DecompileOptions, decompile_rpyc

    direct = decompile_rpyc((DATA / "script.rpyc").read_bytes(), DecompileOptions())
    assert (out / "game/script.rpy").read_text(encoding="utf-8") == direct.text
    assert "label start:" in _nonblank(direct.text)
    # statement names for save compatibility
    assert (out / "old-game/script.rpyc").read_bytes() == (DATA / "script.rpyc").read_bytes()
    assert not list((out / "game").rglob("*.rpyc"))
