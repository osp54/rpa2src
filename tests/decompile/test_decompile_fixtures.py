"""Decompiler tests against real SDK-compiled fixtures in tests/data/rpyc/."""

from __future__ import annotations

import ast as pyast
import re
import zlib
from pathlib import Path

import pytest

from rpa2src.decompiler import (
    DecompileError,
    DecompileOptions,
    LoadedScript,
    decompile,
    decompile_rpyc,
    dump_ast,
    load_rpyc,
    scan,
)
from rpa2src.errors import FormatError
from rpa2src.formats import rpyc

DATA = Path(__file__).resolve().parent.parent / "data" / "rpyc"
VERSION_DIRS = sorted(p for p in DATA.iterdir() if p.is_dir())
ALL_RPYC = sorted(DATA.rglob("*.rpyc"))
OWN_VERSIONS = ["7.4.11", "8.3.7", "8.6.2"]


def _id(path: Path) -> str:
    return path.relative_to(DATA).as_posix()


def _sl_names(directory: Path) -> dict[str, tuple[str, str]]:
    names: dict[str, tuple[str, str]] = {}
    for path in directory.rglob("*.rpyc"):
        names.update(scan(load_rpyc(path.read_bytes())).sl_displayables)
    return names


def _significant(text: str) -> list[str]:
    """Lines without comments and blank lines (how unrpyc validates its expectations)."""
    out = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        out.append(line.rstrip())
    return out


def _load(version: str, name: str) -> LoadedScript:
    return load_rpyc((DATA / version / name).read_bytes())


def test_fixture_layout():
    assert ALL_RPYC, "no fixtures found"
    for version in OWN_VERSIONS:
        assert (DATA / version / "script.rpyc").is_file()


@pytest.mark.parametrize("path", ALL_RPYC, ids=_id)
def test_every_fixture_decompiles(path: Path):
    version_dir = DATA / path.relative_to(DATA).parts[0]
    options = DecompileOptions(sl_custom_names=_sl_names(version_dir))
    result = decompile_rpyc(path.read_bytes(), options)
    assert result.text.endswith("\n")
    assert result.text.strip()
    assert not [d for d in result.diagnostics if d.level == "error"]
    assert result.source_filename and result.source_filename.endswith(
        path.with_suffix(".rpy").name)
    # line_layout="preserve" keeps statements on their original lines, so the output is
    # never longer than the source
    source = path.with_suffix(".rpy")
    original = source.read_text(encoding="utf-8-sig").splitlines()
    assert len(result.text.splitlines()) <= len(original) + 1


@pytest.mark.parametrize("path", ALL_RPYC, ids=_id)
def test_dump_ast(path: Path):
    script = load_rpyc(path.read_bytes())
    full = dump_ast(script)
    comparable = dump_ast(script, comparable=True)
    assert full and comparable
    assert dump_ast(script, comparable=True) == comparable  # does not mutate the AST
    assert "renpy.ast." in comparable
    assert "PyExpr" not in dump_ast(script, no_pyexpr=True)


@pytest.mark.parametrize(
    "name", sorted(p.name for p in (DATA / "8.2-unrpyc").rglob("*.rpyc")))
def test_matches_unrpyc_expected(name: str):
    path = next((DATA / "8.2-unrpyc").rglob(name))
    expected = path.with_name(path.stem + ".expected.rpy").read_text(encoding="utf-8")
    text = decompile_rpyc(path.read_bytes()).text
    assert _significant(text) == _significant(expected)


@pytest.mark.parametrize("version", OWN_VERSIONS)
def test_script_round_trips_textually(version: str):
    """Statement lines of the hand-written corpus come back verbatim (modulo spelling)."""
    text = decompile(_load(version, "script.rpyc")).text
    produced = text.splitlines()
    original = (DATA / version / "script.rpy").read_text(encoding="utf-8").splitlines()
    for i, line in enumerate(original):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if any(k in line for k in (" at slide_in", "call greet", ".inner")):
            continue  # reordered clauses / normalised spelling, checked below
        if line.endswith('":'):
            continue  # menu choices have no line numbers; they follow the caption
        assert produced[i] == line, f"line {i + 1}"
    assert "label local_test.inner:" in text
    assert re.search(r"show eileen happy as eileen_left behind logo zorder 2 "
                     r"at slide_in\(delay=0.5\)", text)


@pytest.mark.parametrize("version", OWN_VERSIONS)
def test_python_blocks_are_valid_python(version: str):
    text = decompile(_load(version, "options.rpyc")).text
    body = text.split("init python:\n", 1)[1].split("\n\n", 2)
    code = "\n".join(line[4:] for line in "\n\n".join(body[:2]).splitlines())
    pyast.parse(code)
    assert "init offset = 1" in text
    assert "python early:" in text


@pytest.mark.parametrize("version", OWN_VERSIONS)
def test_scan(version: str):
    meter = scan(_load(version, "00meter.rpyc"))
    assert meter.sl_displayables == {"Meter": ("meter", "0")}
    assert meter.source_filename == "game/00meter.rpy"

    options = scan(_load(version, "options.rpyc"))
    assert options.config_settings["config.name"] == '_("Decompiler Corpus")'
    assert options.config_settings["config.developer"] == "True"
    assert options.config_settings["config.searchpath"] == "+= [ ]"
    assert options.uses_custom_loader == [
        "config.file_open_callback set at game/options.rpy:14"]

    plain = scan(_load(version, "script.rpyc"))
    assert plain.uses_custom_loader == []
    assert plain.sl_displayables == {}


@pytest.mark.parametrize("version", OWN_VERSIONS)
def test_custom_sl_displayable(version: str):
    script = _load(version, "screens.rpyc")
    with pytest.raises(DecompileError) as exc:
        decompile(script)
    assert exc.value.code == "DEC031"
    assert isinstance(exc.value, FormatError)

    permissive = decompile(script, DecompileOptions(permissive=True))
    assert [d.code for d in permissive.diagnostics] == ["DEC031"]

    names = {"Meter": ("meter", "0")}
    for key in ("Meter", "store.Meter"):
        result = decompile(script, DecompileOptions(sl_custom_names={key: names["Meter"]}))
        assert "        meter value points xpos 0.5" in result.text.splitlines()


@pytest.mark.parametrize("version", OWN_VERSIONS)
def test_compact_layout(version: str):
    script = _load(version, "script.rpyc")
    preserve = decompile(script).text
    compact = decompile(script, DecompileOptions(line_layout="compact")).text
    assert _significant(preserve) == _significant(compact)
    assert "\n\n\n" not in compact
    assert len(compact.splitlines()) <= len(preserve.splitlines())


@pytest.mark.parametrize("version", OWN_VERSIONS)
def test_init_offset_option(version: str):
    script = _load(version, "options.rpyc")
    on = decompile(script).text
    off = decompile(script, DecompileOptions(init_offset="off")).text
    assert "init offset = 1" in on
    assert "init offset" not in off
    assert re.search(r"^init 1 python:", off, re.M)


@pytest.mark.parametrize("version", OWN_VERSIONS)
def test_translation_file(version: str):
    text = decompile(_load(version, "tl/french/script.rpyc")).text
    assert "translate french start_" in text
    assert 'e "Bonjour ! Ceci est un test du décompilateur."' in text
    assert 'new "Que devons-nous tester ?"' in text


@pytest.mark.parametrize("version", OWN_VERSIONS)
def test_translate_option(version: str):
    script = _load(version, "script.rpyc")
    result = decompile(script, DecompileOptions(translate="french"))
    assert [d.code for d in result.diagnostics] == ["DEC041"]

    tl = _load(version, "tl/french/script.rpyc")
    merged = LoadedScript(meta=script.meta, stmts=script.stmts + tl.stmts, slot=1,
                          diagnostics=[])
    before = dump_ast(merged)
    text = decompile(merged, DecompileOptions(translate="french")).text
    assert dump_ast(merged) == before  # the script is not modified
    head = text.split("translate french", 1)[0]
    assert 'e "Bonjour ! Ceci est un test du décompilateur."' in head
    assert 'e "Hello! This is a test of the decompiler."' not in head


def test_testcase_old_language():
    for version in ("7.4.11", "8.3.7"):
        text = decompile(_load(version, "testcases.rpyc")).text
        assert "testcase corpus_smoke:" in text
        assert 'click until "Hello"' in text


def test_eight_only_syntax():
    text = decompile(_load("8.6.2", "eight.rpyc")).text
    assert 'return f"{points} points ({half=})"' in text
    assert "at transform:" in text
    assert "camera:" in text


def test_slot2_fallback():
    original = (DATA / "8.3.7" / "script.rpyc").read_bytes()
    slot1 = rpyc.read_container(original).first_pickle(prefer=(1,))[1]
    data = rpyc.write_container({2: slot1})
    script = load_rpyc(data)
    assert script.slot == 2
    assert [d.code for d in script.diagnostics] == ["RPYC020"]
    assert decompile(script).text == decompile(load_rpyc(original)).text


def test_garbage_is_rejected():
    with pytest.raises(FormatError):
        load_rpyc(b"RENPY RPC2" + b"\0" * 64)
    with pytest.raises(FormatError):
        load_rpyc(b"not an rpyc file at all")


def test_try_harder_reads_a_bare_zlib_pickle():
    original = (DATA / "8.3.7" / "script.rpyc").read_bytes()
    payload = rpyc.read_container(original).first_pickle(prefer=(1,))[1]
    obfuscated = b"XXXX" + zlib.compress(payload)
    with pytest.raises(FormatError):
        load_rpyc(obfuscated)
    script = load_rpyc(obfuscated, DecompileOptions(try_harder=True))
    assert "RPYC041" in [d.code for d in script.diagnostics]
    assert decompile(script).text == decompile(load_rpyc(original)).text


def test_init_offset_only_for_engines_that_have_it() -> None:
    from pathlib import Path

    from rpa2src.decompiler import DecompileOptions, decompile_rpyc

    data = (Path(__file__).parent.parent / "data" / "rpyc" / "7.4.11" / "options.rpyc").read_bytes()
    assert "init offset" in decompile_rpyc(data, DecompileOptions()).text
    old = decompile_rpyc(data, DecompileOptions(renpy_version=(6, 18, 3))).text
    assert "init offset" not in old
    assert "init 1:" in old or "init 1 " in old
    forced = decompile_rpyc(data, DecompileOptions(init_offset="on", renpy_version=(6, 18, 3)))
    assert "init offset" in forced.text


@pytest.mark.parametrize("version", ["6.18.3", "6.99.14.3"])
def test_screen_language_1(version: str):
    src = decompile_rpyc((DATA / version / "sl1.rpyc").read_bytes()).text
    lines = {line.strip() for line in src.splitlines()}
    for line in (
        'screen 1 sl1_hello(who="world"):',
        'text "Hello, [who]!" size 30',
        "screen 1 sl1_settings tag menu:",
        "modal True",
        "default page = 1",
        "$ total = 3",
        "has vbox",
        "for p in pages:",
        "textbutton labels[p]:",
        'action SetScreenVariable("page", p + 1)',
        "elif page == 2:",
        "grid 2 2:",
        'viewport id "vp":',
        'use sl1_hello(who="you")',
        "use sl1_hello",
        "hotspot (110, 10, 100, 100):",
    ):
        assert line in lines, line
