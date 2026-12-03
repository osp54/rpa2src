"""CLI extras: --config, --log-file, ls --tree, cat --decompile, ast --format json/--slot."""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest

from rpa2src.cli.main import main
from rpa2src.formats import rpa

FIXTURE = Path(__file__).parent.parent / "data" / "rpyc" / "8.6.2" / "script.rpyc"


def run(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, str, str]:
    code = main(list(argv))
    out, err = capsys.readouterr()
    return code, out, err


@pytest.fixture
def real_game(game_root: Path) -> Path:
    (game_root / "game" / "real.rpa").write_bytes(rpa.write_archive(
        {"story.rpyc": FIXTURE.read_bytes()}))
    return game_root


def test_ls_tree(game_root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, out, _ = run(capsys, "--color", "never", "ls", str(game_root), "--tree",
                       "--include", "tl/*/*", "--include", "gui/*")
    assert code == 0
    assert out.splitlines() == [
        "├── gui/", "│   └── textbox.png", "└── tl/", "    └── russian/",
        "        └── script.rpyc"]
    code, out, _ = run(capsys, "--color", "never", "ls", str(game_root), "--tree", "-l",
                       "--include", "gui/*")
    assert out.splitlines()[1].endswith("13  dir:game")


def test_cat_decompile(real_game: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, out, _ = run(capsys, "cat", str(real_game), "story.rpyc", "--decompile")
    assert code == 0 and "label start:" in out
    code, _, err = run(capsys, "cat", str(real_game), "gui/textbox.png", "--decompile")
    assert code == 1 and "IN033" in err


def test_ast_json_and_slot(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, out, _ = run(capsys, "ast", str(FIXTURE), "--format", "json")
    assert code == 0
    data = json.loads(out)
    assert data["schema"] == "rpa2src.ast/1" and data["slot"] == 1
    classes = {s["_class"] for s in data["statements"]}
    assert "renpy.ast.Label" in classes
    code, out, _ = run(capsys, "ast", str(FIXTURE), "--slot", "2", "--format", "json")
    assert code == 0 and json.loads(out)["slot"] == 2
    code, out, _ = run(capsys, "ast", str(FIXTURE), "--comparable")
    assert code == 0 and "renpy.ast.Label" in out


def _write(tmp_path: Path, text: str) -> Path:
    p = tmp_path / "rpa2src.toml"
    p.write_text(text)
    return p


def test_config_defaults_and_precedence(real_game: Path, tmp_path: Path,
                                        capsys: pytest.CaptureFixture[str],
                                        monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = _write(tmp_path, '[global]\nquiet = true\n\n[ls]\nlong = true\nsort = "size"\n'
                           '[convert]\nscripts = "skip"\nreport = "json"\n')
    code, out, err = run(capsys, "--config", str(cfg), "ls", str(real_game),
                         "--include", "gui/*")
    assert code == 0 and out.splitlines()[0].lstrip().startswith("SIZE")
    # the command line wins
    code, out, _ = run(capsys, "--config", str(cfg), "ls", str(real_game), "--sort", "name",
                       "--include", "*.png")
    lines = [line.split()[-1] for line in out.splitlines()[1:]]
    assert lines == sorted(lines, key=str.lower)
    # from the environment, for convert
    monkeypatch.setenv("RPA2SRC_CONFIG", str(cfg))
    out_dir = tmp_path / "proj"
    code, _, err = run(capsys, "convert", str(real_game), "-o", str(out_dir))
    assert code in (0, 3), err
    assert not (out_dir / "game" / "story.rpy").exists()  # scripts = "skip"
    assert (out_dir / ".rpa2src" / "report.json").exists()
    assert err == ""  # quiet


@pytest.mark.parametrize(("text", "needle"), [
    ("[global\n", "IN060"),
    ("[nope]\nx = 1\n", "unknown section"),
    ("[ls]\nnope = 1\n", "unknown option"),
    ("[ls]\nsort = \"random\"\n", "must be one of"),
    ("[ls]\nlong = \"yes\"\n", "true or false"),
    ("[global]\nplugin = [\"x.py\"]\n", "not allowed"),
    ("[convert]\nyes = true\n", "not allowed"),
    ("[global]\njobs = \"many\"\n", "IN061"),
])
def test_config_errors(text: str, needle: str, game_root: Path, tmp_path: Path,
                       capsys: pytest.CaptureFixture[str]) -> None:
    cfg = _write(tmp_path, text)
    code, _, err = run(capsys, "--config", str(cfg), "ls", str(game_root))
    assert code == 1 and needle in err


def test_config_missing(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, _, err = run(capsys, "--config", str(tmp_path / "none.toml"), "plugins")
    assert code == 1 and "IN060" in err


def test_documented_config_example_is_valid(tmp_path: Path, game_root: Path,
                                            capsys: pytest.CaptureFixture[str]) -> None:
    doc = (Path(__file__).parents[2] / "docs" / "CLI.md").read_text("utf-8")
    example = doc.split("## Config", 1)[1].split("```toml\n", 1)[1].split("```", 1)[0]
    cfg = _write(tmp_path, example)
    code, _, err = run(capsys, "--config", str(cfg), "ls", str(game_root))
    assert code == 0, err


def test_log_file(real_game: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    log = tmp_path / "debug.log"
    out_dir = tmp_path / "proj"
    code, _, _ = run(capsys, "-q", "--log-file", str(log), "convert", str(real_game),
                     "-o", str(out_dir))
    assert code in (0, 3)
    text = log.read_text("utf-8")
    assert "argv:" in text and "exit code" in text
    assert '"type": "diag"' in text  # diagnostics are logged even with -q
    code, _, err = run(capsys, "--log-file", str(tmp_path / "missing" / "x.log"), "plugins")
    assert code == 1 and "IN025" in err
    shutil.rmtree(out_dir)


def test_drag_and_drop_asks_when_the_output_exists(
        game_root: Path, capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch) -> None:
    out = game_root.parent / f"{game_root.name}-src"
    assert run(capsys, str(game_root))[0] in (0, 3)  # `rpa2src <path>` = convert
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    answers = iter(["x", "o"])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    code, _, err = run(capsys, str(game_root))
    assert code in (0, 3) and "IN022" in err
    assert (out / ".rpa2src" / "manifest.json").exists()
    monkeypatch.setattr("builtins.input", lambda prompt="": "c")
    code, _, err = run(capsys, str(game_root))
    assert code == 1 and "cancelled" in err
    # an explicit command never asks
    code, _, err = run(capsys, "convert", str(game_root))
    assert code == 1 and "IN022" in err and "cancelled" not in err


def test_pause_when_owning_the_console(monkeypatch: pytest.MonkeyPatch,
                                       capsys: pytest.CaptureFixture[str]) -> None:
    import rpa2src.cli.main as cli

    if sys.platform != "win32":
        assert cli.owns_console() is False
    asked = []
    monkeypatch.setattr(cli, "owns_console", lambda: True)
    monkeypatch.setattr("builtins.input", lambda prompt="": asked.append(prompt) or "")
    monkeypatch.setattr("sys.argv", ["rpa2src", "--version"])
    with pytest.raises(SystemExit):
        cli.main()
    assert asked and "Press Enter" in asked[0]
