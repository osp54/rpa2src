"""The public API (docs/API.md): every name resolves, and the documented example runs."""

from __future__ import annotations

import importlib
import subprocess
import sys
from pathlib import Path

import pytest

import rpa2src
from rpa2src.formats import rpa

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "tests" / "data" / "rpyc" / "8.6.2" / "script.rpyc"

#: the frozen surface; adding a name is fine (update this list), removing one is not
PUBLIC = {
    "__version__", "plugins", "open_game", "Game", "Entry", "GameVFS", "Selector",
    "convert", "ConvertOptions", "ConvertResult", "extract", "ExtractOptions",
    "ExtractResult", "load_rpyc", "decompile", "decompile_rpyc", "scan", "dump_ast",
    "ast_json", "DecompileOptions", "DecompileResult", "LoadedScript", "ScanInfo",
    "verify_project", "VerifyResult", "Sdk", "open_sdk", "find_cached", "download",
    "parse_version", "inject", "InjectOptions", "InjectResult", "Diagnostic", "Level",
    "Event", "Rpa2SrcError", "FormatError", "InputError", "LimitExceeded",
    "UnsafePickleError",
}


def test_all_names_resolve() -> None:
    assert set(rpa2src.__all__) == PUBLIC
    for name in rpa2src.__all__:
        assert getattr(rpa2src, name) is not None, name
    with pytest.raises(AttributeError):
        rpa2src.nope  # noqa: B018


def test_functions_are_not_shadowed_by_subpackages() -> None:
    importlib.import_module("rpa2src.decompiler")
    importlib.import_module("rpa2src.injection")
    importlib.import_module("rpa2src.verify")
    assert callable(rpa2src.decompile) and callable(rpa2src.inject)
    assert callable(rpa2src.verify_project)


def test_import_is_cheap() -> None:
    code = ("import sys, rpa2src; "
            "print(sorted(m for m in sys.modules if m.startswith('rpa2src.')))")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                         check=True).stdout
    assert out.strip() == "[]"


def test_documented_example_runs(game_root: Path, tmp_path: Path,
                                 capsys: pytest.CaptureFixture[str]) -> None:
    (game_root / "game" / "real.rpa").write_bytes(rpa.write_archive(
        {"script.rpyc": FIXTURE.read_bytes()}))
    doc = (ROOT / "docs" / "API.md").read_text("utf-8")
    example = doc.split("```python\n", 1)[1].split("```", 1)[0]
    exec(compile(example, "API.md", "exec"), {"GAME": game_root, "OUT": tmp_path})
    out = capsys.readouterr().out
    assert "7.4.11" in out and "images" in out
    assert (tmp_path / "project" / ".rpa2src" / "manifest.json").exists()
