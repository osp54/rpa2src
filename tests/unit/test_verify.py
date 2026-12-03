"""verify: AST diff, SDK handling, and the whole flow with a fake and (opt-in) a real SDK."""

from __future__ import annotations

import io
import json
import os
import shutil
import sys
import tarfile
from pathlib import Path
from typing import Any

import pytest

from rpa2src.api import open_game
from rpa2src.decompiler import DecompileOptions, load_rpyc
from rpa2src.errors import InputError, Rpa2SrcError
from rpa2src.formats import rpa
from rpa2src.pipeline.convert import ConvertOptions, convert
from rpa2src.verify import (
    cache_dir,
    compare,
    download,
    find_cached,
    open_sdk,
    parse_version,
    verify_project,
)
from rpa2src.verify import sdk as sdk_mod

DATA = Path(__file__).resolve().parent.parent / "data" / "rpyc"


def _stmts(path: Path) -> Any:
    return load_rpyc(path.read_bytes(), DecompileOptions()).stmts


def _find(stmts: Any, cls: str) -> Any:
    for s in stmts:
        if type(s).__name__ == cls:
            return s
        for sub in getattr(s, "block", None) or []:
            if type(sub).__name__ == cls:
                return sub
    raise AssertionError(cls)


# -- AST diff ---------------------------------------------------------------------------


def test_compare_verdicts() -> None:
    a, b = _stmts(DATA / "8.6.2/script.rpyc"), _stmts(DATA / "8.6.2/script.rpyc")
    assert compare(a, b).verdict == "identical"

    say = _find(b, "Say")
    say.linenumber += 1
    assert compare(a, b).verdict == "equivalent"
    say.constant = 2  # a screen-analysis cache old SDKs pickled into .rpyc files
    assert compare(a, b).verdict == "equivalent"

    # a python block's hash covers its indentation in the file, not just the code
    python = _find(b, "Python")
    python.code.hashcode ^= 1
    assert compare(a, b).verdict == "equivalent"
    python.code.source += "\n"
    assert compare(a, b).verdict == "differs"
    python.code.source = python.code.source[:-1]

    say.what = "changed"
    c = compare(a, b)
    assert c.verdict == "differs"
    assert c.path is not None and c.path.endswith(".what")
    assert c.recompiled == "'changed'"


def test_compare_length_mismatch() -> None:
    a = _stmts(DATA / "8.6.2/script.rpyc")
    c = compare(a, a[:-1])
    assert c.verdict == "differs" and c.path is not None


# -- SDK handling -----------------------------------------------------------------------


def _fake_sdk_tree(root: Path, version: str = "9.9.9") -> Path:
    (root / "renpy").mkdir(parents=True)
    major, minor, patch = version.split(".")
    (root / "renpy" / "__init__.py").write_text(
        f"version_tuple = ({major}, {minor}, {patch}, vc_version)\n")
    (root / "renpy.py").write_text("")
    return root


def test_sdk_helpers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert parse_version("8.3.7") == (8, 3, 7)
    assert parse_version("8.3.7.25031702") == (8, 3, 7)
    with pytest.raises(InputError):
        parse_version("8.x")
    with pytest.raises(InputError):
        open_sdk(tmp_path)

    monkeypatch.setenv("RPA2SRC_CACHE_DIR", str(tmp_path / "cache"))
    assert cache_dir() == tmp_path / "cache" / "sdk"
    assert find_cached((9, 9, 9)) is None
    _fake_sdk_tree(cache_dir() / "renpy-9.9.9-sdk")
    found = find_cached((9, 9, 9))
    assert found is not None and found.version == (9, 9, 9)


def _tarball(members: dict[str, bytes], links: dict[str, str] | None = None) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:bz2") as tar:
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
        for name, target in (links or {}).items():
            info = tarfile.TarInfo(name)
            info.type = tarfile.SYMTYPE
            info.linkname = target
            tar.addfile(info)
    return buf.getvalue()


class _Response(io.BytesIO):
    def __init__(self, data: bytes) -> None:
        super().__init__(data)
        self.headers = {"Content-Length": str(len(data))}


def test_download(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RPA2SRC_CACHE_DIR", str(tmp_path / "cache"))
    data = _tarball({
        "renpy-9.9.9-sdk/renpy.py": b"",
        "renpy-9.9.9-sdk/renpy/__init__.py": b"version_tuple = (9, 9, 9, vc_version)\n",
    })
    urls: list[str] = []

    def fake_urlopen(url: str, timeout: float) -> _Response:
        urls.append(url)
        return _Response(data)

    monkeypatch.setattr(sdk_mod.urllib.request, "urlopen", fake_urlopen)
    seen: list[int] = []
    sdk = download((9, 9, 9), lambda done, total: seen.append(done))
    assert sdk.version == (9, 9, 9) and sdk.root == cache_dir() / "renpy-9.9.9-sdk"
    assert urls == ["https://www.renpy.org/dl/9.9.9/renpy-9.9.9-sdk.tar.bz2"]
    assert seen[-1] == len(data)
    download((9, 9, 9))  # cached: no second request
    assert len(urls) == 1


def test_download_refuses_escaping_members(tmp_path: Path, monkeypatch: pytest.MonkeyPatch
                                           ) -> None:
    monkeypatch.setenv("RPA2SRC_CACHE_DIR", str(tmp_path / "cache"))
    evil = _tarball({"renpy-1.2.3-sdk/renpy.py": b"", "../../escaped.txt": b"x"})
    monkeypatch.setattr(sdk_mod.urllib.request, "urlopen",
                        lambda url, timeout: _Response(evil))
    with pytest.raises((tarfile.TarError, Rpa2SrcError)):
        download((1, 2, 3))
    assert not list(tmp_path.rglob("escaped.txt"))


# -- The whole flow with a fake SDK --------------------------------------------------------

FAKE_RENPY_SH = """\
#!/bin/sh
# Fake SDK: "compiles" by copying pre-built .rpyc files from $FAKE_STORE.
project="$1"
if [ -n "$FAKE_ERROR" ]; then echo "$FAKE_ERROR" > "$project/errors.txt"; exit 1; fi
cd "$project/game" || exit 1
find . -name '*.rpy' | while read -r f; do cp "$FAKE_STORE/${f#./}c" "${f}c"; done
"""

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="the fake SDK is a sh script")


def _fake_sdk(tmp_path: Path) -> Path:
    root = _fake_sdk_tree(tmp_path / "fake-sdk", "8.6.2")
    (root / "renpy.sh").write_text(FAKE_RENPY_SH)
    return root


def _converted(tmp_path: Path, version: str = "8.6.2") -> Path:
    root = tmp_path / "Game-pc"
    (root / "renpy").mkdir(parents=True)
    (root / "renpy" / "vc_version.py").write_text(f"version = '{version}.1'\n")
    (root / "game").mkdir()
    src = DATA / version
    files = {p.relative_to(src).as_posix(): p.read_bytes() for p in src.rglob("*.rpyc")}
    (root / "game" / "scripts.rpa").write_bytes(rpa.write_archive(files))
    out = tmp_path / "proj"
    res = convert(open_game(root), ConvertOptions(out, jobs=1))
    assert res.status == "ok", [d.format() for d in res.diagnostics]
    return out


@posix_only
def test_verify_with_fake_sdk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = _converted(tmp_path)
    sdk = open_sdk(_fake_sdk(tmp_path))

    # the "compiler" reproduces the originals exactly
    monkeypatch.setenv("FAKE_STORE", str(DATA / "8.6.2"))
    res = verify_project(project, sdk)
    assert res.ok and res.count("differs") == 0
    assert res.count("identical") == len(list((DATA / "8.6.2").rglob("*.rpyc")))
    assert res.workdir is None  # cleaned up

    # a compiler that produces different code for script.rpy
    store = tmp_path / "store"
    shutil.copytree(DATA / "8.6.2", store)
    shutil.copy(DATA / "8.6.2" / "options.rpyc", store / "script.rpyc")
    monkeypatch.setenv("FAKE_STORE", str(store))
    res = verify_project(project, sdk, keep_temp=True)
    assert not res.ok
    bad = [f for f in res.files if f.status == "differs"]
    assert [f.path for f in bad] == ["game/script.rpy"]
    assert res.workdir is not None and (res.workdir / "project/game/script.rpyc").exists()
    doc = res.to_json()
    assert doc["schema"] == "rpa2src.verify/1" and doc["summary"]["differs"] == 1

    # compile errors surface the SDK's message
    monkeypatch.setenv("FAKE_ERROR", "File game/script.rpy, line 3: expected ':'")
    with pytest.raises(Rpa2SrcError) as ei:
        verify_project(project, sdk)
    assert ei.value.code == "VER032" and "expected ':'" in str(ei.value)


@posix_only
def test_verify_without_original_game_uses_old_game(tmp_path: Path,
                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    project = _converted(tmp_path)
    shutil.rmtree(tmp_path / "Game-pc")  # the original game is gone
    monkeypatch.setenv("FAKE_STORE", str(DATA / "8.6.2"))
    res = verify_project(project, open_sdk(_fake_sdk(tmp_path)))
    assert res.ok and "old-game" in res.against


@posix_only
def test_verify_cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                    capsys: pytest.CaptureFixture[str]) -> None:
    from rpa2src.cli.main import main

    project = _converted(tmp_path)
    sdk = _fake_sdk(tmp_path)
    monkeypatch.setenv("FAKE_STORE", str(DATA / "8.6.2"))

    # no --yes without a terminal: refuse, run nothing
    assert main(["verify", str(project), "--sdk", str(sdk)]) == 1
    assert "IN040" in capsys.readouterr().err

    assert main(["verify", str(project), "--sdk", str(sdk), "--yes", "--json"]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["summary"]["differs"] == 0 and doc["sdk"]["version"] == "8.6.2"

    assert main(["verify", str(tmp_path), "--sdk", str(sdk), "--yes"]) == 1
    assert "IN050" in capsys.readouterr().err


# -- Real SDKs (opt-in) -------------------------------------------------------------------


def _real_sdks() -> list[Path]:
    value = os.environ.get("RPA2SRC_TEST_SDK", "")
    return [Path(p) for p in value.split(os.pathsep) if p and (Path(p) / "renpy.py").exists()]


@pytest.mark.skipif(not _real_sdks(), reason="set RPA2SRC_TEST_SDK to run with real SDKs")
@pytest.mark.parametrize("sdk_path", _real_sdks(), ids=lambda p: p.name)
def test_verify_real_sdk(sdk_path: Path, tmp_path: Path) -> None:
    sdk = open_sdk(sdk_path)
    # fixture directories are named by the full version (6.99.14.3), the SDK says 6.99.14
    found = [d.name for d in DATA.iterdir()
             if d.is_dir() and (d.name == sdk.text or d.name.startswith(sdk.text + "."))]
    if not found:
        pytest.skip(f"no fixtures compiled by Ren'Py {sdk.text}")
    res = verify_project(_converted(tmp_path, found[0]), sdk)
    assert res.ok, [f.to_json() for f in res.files if f.status != "identical"]
