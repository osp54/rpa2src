"""Injection mode plumbing, with a stand-in for the game (fake_game.py) as the launcher.

The real thing (a Ren'Py SDK running the payload) is in test_inject_sdk.py.
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest

from rpa2src.api import open_game
from rpa2src.errors import InputError, Rpa2SrcError
from rpa2src.formats import rpa
from rpa2src.injection import INJECTOR, InjectOptions, inject, remove_injector, render_injector
from rpa2src.pipeline.convert import ConvertOptions, convert
from rpa2src.vfs.sources.dump import dump_input, is_dump

FAKE = Path(__file__).with_name("fake_game.py")
DATA = Path(__file__).parent.parent / "data" / "rpyc" / "8.6.2"
PNG = b"\x89PNG\r\n\x1a\n"


def _xor(data: bytes) -> bytes:
    return bytes(b ^ 0x5A for b in data)


@pytest.fixture
def protected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A game whose script.rpyc is obfuscated and whose bg image is encrypted."""
    root = tmp_path / "Prot-pc"
    (root / "renpy").mkdir(parents=True)
    (root / "renpy" / "vc_version.py").write_text("version = '8.6.2.26112614'\n")
    game = root / "game"
    (game / "images").mkdir(parents=True)
    (game / "gui").mkdir()
    (game / "scripts.rpa").write_bytes(rpa.write_archive({
        "script.rpyc": b"PROTECT1" + _xor((DATA / "script.rpyc").read_bytes()),
        "options.rpyc": (DATA / "options.rpyc").read_bytes(),
    }))
    (game / "images" / "bg.png").write_bytes(b"ENC1" + _xor(PNG + b"bg"))
    (game / "gui" / "ok.png").write_bytes(PNG + b"OK")
    # what the running game hands over: the plain compiled scripts
    plain = tmp_path / "plain"
    plain.mkdir()
    for name in ("script.rpyc", "options.rpyc"):
        shutil.copy(DATA / name, plain / name)
    monkeypatch.setenv("FAKE_GAME_SCRIPTS", str(plain))
    monkeypatch.delenv("FAKE_GAME_MODE", raising=False)
    return root


def _opts(out: Path, **kw: object) -> InjectOptions:
    return InjectOptions(out, command=[sys.executable, str(FAKE)], **kw)  # type: ignore[arg-type]


def _left_behind(root: Path) -> list[str]:
    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*")
                  if p.is_file() and "renpy" not in p.parts)


def test_inject_ok_and_cleanup(protected: Path, tmp_path: Path) -> None:
    before = _left_behind(protected)
    dump = tmp_path / "Prot-pc-dump"
    res = inject(open_game(protected), _opts(dump))

    assert (res.renpy, res.python, res.scripts, res.files) == ("8.6.2", "3.12.0", 2, 1)
    assert [d.code for d in res.diagnostics] == ["INJ021"]
    assert res.diagnostics[0].path == "broken.png"
    assert "no such file" in res.diagnostics[0].message
    # auto: encrypted-looking files are requested, readable ones are only listed as known
    request = json.loads((dump / "request.json").read_text())
    assert request["files"] == ["images/bg.png"]
    assert request["missing_files"] is True
    assert "gui/ok.png" in request["known"]
    assert (dump / "files" / "images" / "bg.png").read_bytes().startswith(PNG)
    assert is_dump(dump)
    assert dump_input(dump) == str(protected.resolve())
    # the game folder is exactly as before: no injector, log, saves
    assert _left_behind(protected) == before
    assert not (protected / "game" / "saves").exists()
    assert not (dump / ".rpa2src" / "home").exists()


def test_inject_restores_existing_log(protected: Path, tmp_path: Path) -> None:
    (protected / "log.txt").write_text("the player's log\n")
    (protected / "game" / "saves").mkdir()
    (protected / "game" / "saves" / "1-1.save").write_bytes(b"save")
    inject(open_game(protected), _opts(tmp_path / "d"))
    assert (protected / "log.txt").read_text() == "the player's log\n"
    assert (protected / "game" / "saves" / "1-1.save").read_bytes() == b"save"


def test_inject_what(protected: Path, tmp_path: Path) -> None:
    game = open_game(protected)
    inject(game, _opts(tmp_path / "a", what="scripts", include=["gui/ok.png"]))
    assert json.loads((tmp_path / "a" / "request.json").read_text()) == {"files": ["gui/ok.png"]}
    inject(game, _opts(tmp_path / "b", what="all"))
    request = json.loads((tmp_path / "b" / "request.json").read_text())
    assert request == {"files": [], "all_files": True}


def test_inject_crash(protected: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FAKE_GAME_MODE", "crash")
    with pytest.raises(Rpa2SrcError) as exc:
        inject(open_game(protected), _opts(tmp_path / "d"))
    assert exc.value.code == "INJ010"
    assert "crashed during init" in str(exc.value)
    assert not (protected / "traceback.txt").exists()
    assert not (protected / "game" / INJECTOR).exists()


def test_inject_failed(protected: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FAKE_GAME_MODE", "failed")
    with pytest.raises(Rpa2SrcError) as exc:
        inject(open_game(protected), _opts(tmp_path / "d"))
    assert exc.value.code == "INJ012"
    assert "payload exploded" in str(exc.value)


def test_inject_timeout(protected: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FAKE_GAME_MODE", "hang")
    with pytest.raises(Rpa2SrcError) as exc:
        inject(open_game(protected), _opts(tmp_path / "d", timeout=1.5))
    assert exc.value.code == "INJ011"
    assert not (protected / "game" / INJECTOR).exists()
    assert not (protected / "log.txt").exists()


def test_inject_if_exists(protected: Path, tmp_path: Path) -> None:
    game = open_game(protected)
    dump = tmp_path / "d"
    inject(game, _opts(dump))
    with pytest.raises(InputError):
        inject(game, _opts(dump))
    res = inject(game, _opts(dump, if_exists="overwrite"))
    assert res.scripts == 2


def test_render_injector_quotes_the_path(tmp_path: Path) -> None:
    dump = tmp_path / 'we"ird\\dump'
    text = render_injector(dump)
    assert "@@" not in text
    literal = next(x for x in text.splitlines() if "_DUMP = _json.loads(" in x)
    arg = literal.split("_json.loads(", 1)[1].rsplit(")", 1)[0]
    assert json.loads(json.loads(arg)) == str(dump.resolve())
    assert text.startswith("# rpa2src injector")


def test_remove_injector(tmp_path: Path) -> None:
    for name in (INJECTOR, "zzz_rpa2src_inject.rpyc", "zzz_rpa2src_inject.rpyc.bak", "x.rpy"):
        (tmp_path / name).write_text("x")
    removed = remove_injector(tmp_path)
    assert len(removed) == 3
    assert [p.name for p in tmp_path.iterdir()] == ["x.rpy"]


# -- Using a dump in convert ----------------------------------------------------------------


def _kinds(out: Path) -> dict[str, dict]:  # type: ignore[type-arg]
    manifest = json.loads((out / ".rpa2src" / "manifest.json").read_text())
    return {f["path"]: f for f in manifest["files"]}


def test_convert_without_dump_is_partial(protected: Path, tmp_path: Path) -> None:
    res = convert(open_game(protected), ConvertOptions(tmp_path / "p"))
    codes = {d.code for d in res.diagnostics}
    assert "RPYC010" in codes
    assert res.status == "partial"


def test_convert_picks_up_dump(protected: Path, tmp_path: Path) -> None:
    game = open_game(protected)
    inject(game, _opts(protected.with_name("Prot-pc-dump")))
    out = tmp_path / "p"
    res = convert(open_game(protected), ConvertOptions(out))
    assert res.status == "ok", [d.format() for d in res.diagnostics]
    codes = [d.code for d in res.diagnostics]
    assert "INJ030" in codes and "INJ031" in codes
    assert res.dump is not None and res.dump["mode"] == "fill"
    assert "label start:" in (out / "game" / "script.rpy").read_text("utf-8")
    assert (out / "game" / "images" / "bg.png").read_bytes() == PNG + b"DECRYPTED images/bg.png"
    assert (out / "game" / "gui" / "ok.png").read_bytes() == PNG + b"OK"
    assert ".rpa2src/dump/" in (out / ".gitignore").read_text()

    # auto pickup can be switched off
    res = convert(open_game(protected), ConvertOptions(tmp_path / "q", auto_dump=False))
    assert res.status == "partial"
    assert res.dump is None


def test_convert_dump_modes(protected: Path, tmp_path: Path) -> None:
    dump = tmp_path / "elsewhere"
    inject(open_game(protected), _opts(dump, include=["gui/ok.png"]))
    fill = tmp_path / "fill"
    convert(open_game(protected), ConvertOptions(fill, dump=dump))
    assert (fill / "game" / "gui" / "ok.png").read_bytes() == PNG + b"OK"
    over = tmp_path / "over"
    convert(open_game(protected), ConvertOptions(over, dump=dump, dump_mode="override"))
    assert (over / "game" / "gui" / "ok.png").read_bytes() == PNG + b"DECRYPTED gui/ok.png"


def test_convert_bad_dump(protected: Path, tmp_path: Path) -> None:
    with pytest.raises(InputError) as exc:
        convert(open_game(protected), ConvertOptions(tmp_path / "p", dump=tmp_path))
    assert exc.value.code == "INJ040"


def test_convert_inject(protected: Path, tmp_path: Path) -> None:
    out = tmp_path / "p"
    res = convert(open_game(protected), ConvertOptions(out, inject=_opts(tmp_path / "ignored")))
    assert res.status == "ok", [d.format() for d in res.diagnostics]
    assert is_dump(out / ".rpa2src" / "dump")
    assert not (tmp_path / "ignored").exists()
    assert "label start:" in (out / "game" / "script.rpy").read_text("utf-8")

    dry = convert(open_game(protected), ConvertOptions(tmp_path / "dry", dry_run=True,
                                                       inject=_opts(tmp_path / "x")))
    assert "INJ032" in {d.code for d in dry.diagnostics}
    assert not (tmp_path / "dry").exists()


# -- CLI ---------------------------------------------------------------------------------


def _cli(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, str, str]:
    from rpa2src.cli.main import main

    code = main(list(argv))
    out, err = capsys.readouterr()
    return code, out, err


@pytest.fixture
def fake_launcher(monkeypatch: pytest.MonkeyPatch) -> None:
    import rpa2src.injection.run as run

    monkeypatch.setattr(run, "launch_command", lambda game: [sys.executable, str(FAKE)])


def test_cli_inject_needs_confirmation(protected: Path, tmp_path: Path,
                                       capsys: pytest.CaptureFixture[str]) -> None:
    code, _, err = _cli(capsys, "inject", str(protected), "-o", str(tmp_path / "d"))
    assert code == 1 and "IN040" in err
    assert not (tmp_path / "d").exists()


@pytest.mark.usefixtures("fake_launcher")
def test_cli_inject_then_convert(protected: Path, tmp_path: Path,
                                 capsys: pytest.CaptureFixture[str]) -> None:
    code, out, err = _cli(capsys, "inject", str(protected), "--yes")
    assert code == 0, err
    assert "Next: rpa2src convert" in out + err
    code, out, err = _cli(capsys, "convert", str(protected), "-o", str(tmp_path / "p"), "--json")
    assert code == 0, err
    lines = [json.loads(x) for x in out.splitlines()]
    assert "INJ030" in {x.get("code") for x in lines}
    code, _, err = _cli(capsys, "convert", str(protected), "-o", str(tmp_path / "q"), "--no-dump")
    assert code == 3, err


@pytest.mark.usefixtures("fake_launcher")
def test_cli_convert_inject(protected: Path, tmp_path: Path,
                            capsys: pytest.CaptureFixture[str]) -> None:
    out = tmp_path / "p"
    code, _, err = _cli(capsys, "convert", str(protected), "-o", str(out), "--inject", "--yes")
    assert code == 0, err
    assert (out / "game" / "script.rpy").is_file()
    code, _, err = _cli(capsys, "convert", str(protected), "-o", str(tmp_path / "x"),
                        "--inject", "--dump", str(out))
    assert code == 1 and "IN042" in err


def test_cli_inject_exit_codes(protected: Path, tmp_path: Path,
                               capsys: pytest.CaptureFixture[str]) -> None:
    code, _, err = _cli(capsys, "inject", str(protected), "--yes", "--no-launch",
                        "--timeout", "0.5", "-o", str(tmp_path / "d"))
    assert code == 5 and "INJ011" in err
    assert not (protected / "game" / INJECTOR).exists()
    (protected / "game" / INJECTOR).write_text("leftover")
    code, out, err = _cli(capsys, "inject", str(protected), "--remove")
    assert code == 0 and "removed" in out + err
    assert not (protected / "game" / INJECTOR).exists()
