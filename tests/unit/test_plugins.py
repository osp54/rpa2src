"""Plugins (DESIGN §5.12): loading, every extension point, worker processes, CLI."""

from __future__ import annotations

import json
import textwrap
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from rpa2src import plugins
from rpa2src.api import open_game
from rpa2src.cli.main import main
from rpa2src.pipeline.convert import ConvertOptions, convert

FIXTURES = Path(__file__).parent.parent / "data" / "rpyc" / "8.6.2"
KEY = 0x42
PNG = b"\x89PNG\r\n\x1a\n" + b"pixels" * 10

PLUGIN = '''
import json
from pathlib import Path

from rpa2src.formats import rpa

NAME = "test-game"
VERSION = "1.2"
KEY = 0x42


def xor(data):
    return bytes(b ^ KEY for b in data)


def decrypt(data):
    if data.startswith(b"MYGAME"):
        return xor(data[6:])
    return None


def archive(f, size, head):
    # CUSTARC1 <8-byte little-endian index offset> ... files ... json index
    if not head.startswith(b"CUSTARC1"):
        return None
    f.seek(8)
    offset = int.from_bytes(f.read(8), "little")
    f.seek(offset)
    raw = json.loads(f.read().decode("utf-8"))
    return rpa.parse_index({k: [tuple(s) for s in v] for k, v in raw.items()},
                           "CUSTARC1", 0, size)


def decode(logical, data):
    if data.startswith(b"ENC1"):
        return xor(data[4:])
    return None


def post(project, manifest):
    (Path(project) / "PLUGIN.txt").write_text("%d files" % len(manifest["files"]))


def register(reg):
    reg.add_rpyc_decryptor(decrypt)
    reg.add_archive_strategy(archive)
    reg.add_asset_decoder(decode)
    reg.add_post_processor(post)
    reg.add_sl_displayable("my_widget", "renpy.display.layout.Null", "0")
'''


def _xor(data: bytes) -> bytes:
    return bytes(b ^ KEY for b in data)


def _custom_archive(files: dict[str, bytes]) -> bytes:
    body = bytearray()
    index: dict[str, list[list[int]]] = {}
    for name, data in files.items():
        index[name] = [[16 + len(body), len(data)]]
        body += data
    offset = 16 + len(body)
    return b"CUSTARC1" + offset.to_bytes(8, "little") + bytes(body) + json.dumps(
        index).encode()


@pytest.fixture(autouse=True)
def _reset() -> Iterator[None]:
    yield
    plugins.load((), entry_points=False)


@pytest.fixture
def plugin_file(tmp_path: Path) -> Path:
    p = tmp_path / "test_game_plugin.py"
    p.write_text(PLUGIN)
    return p


@pytest.fixture
def protected(make_game: Callable[..., Path]) -> Path:
    root = make_game("Prot-pc", version="8.3.7")
    game = root / "game"
    for p in game.glob("*.rpa"):
        p.unlink()
    (game / "old.rpi").unlink()
    script = (FIXTURES / "script.rpyc").read_bytes()
    (game / "scripts.rpa").write_bytes(_custom_archive({
        "script.rpyc": b"MYGAME" + _xor(script),
        "options.rpyc": (FIXTURES / "options.rpyc").read_bytes(),
    }))
    (game / "images").mkdir()
    (game / "images" / "secret.png").write_bytes(b"ENC1" + _xor(PNG))
    return root


def test_load_file_plugin(plugin_file: Path) -> None:
    loaded = plugins.load([str(plugin_file)], entry_points=False)
    assert [p.name for p in loaded] == ["test-game"]
    p = loaded[0]
    assert p.version == "1.2"
    assert p.provides == ["rpyc decryptor", "archive strategy", "asset decoder",
                          "post-processor", "screen displayable"]
    reg = plugins.registry()
    assert reg.sl_displayables == {"my_widget": ("renpy.display.layout.Null", "0")}
    assert plugins.executor_args()["initargs"] == ((str(plugin_file.resolve()),), False)


def test_bad_plugins(tmp_path: Path) -> None:
    with pytest.raises(plugins.PluginError, match="not found"):
        plugins.load([str(tmp_path / "missing.py")], entry_points=False)
    (tmp_path / "noreg.py").write_text("X = 1\n")
    with pytest.raises(plugins.PluginError, match="register"):
        plugins.load([str(tmp_path / "noreg.py")], entry_points=False)
    (tmp_path / "boom.py").write_text("raise RuntimeError('boom')\n")
    with pytest.raises(plugins.PluginError, match="import"):
        plugins.load([str(tmp_path / "boom.py")], entry_points=False)
    (tmp_path / "badreg.py").write_text(
        "def register(reg):\n    reg.add_sl_displayable('x', 'y', children='lots')\n")
    with pytest.raises(plugins.PluginError, match="failed to register"):
        plugins.load([str(tmp_path / "badreg.py")], entry_points=False)
    assert plugins.loaded() == []


def _archive_codes(root: Path) -> set[str]:
    return {d.code for d in open_game(root).vfs.diagnostics}


def test_without_plugin_the_archive_is_unreadable(protected: Path) -> None:
    assert "ARC010" in _archive_codes(protected)


@pytest.mark.parametrize("jobs", [1, 2])
def test_convert_with_plugin(protected: Path, plugin_file: Path, tmp_path: Path,
                             jobs: int) -> None:
    plugins.load([str(plugin_file)], entry_points=False)
    out = tmp_path / f"proj{jobs}"
    # no executor_factory: real worker processes, which must load the plugin themselves
    res = convert(open_game(protected), ConvertOptions(out, jobs=jobs))
    codes = {d.code for d in res.diagnostics}
    assert res.status == "ok", [d.format() for d in res.diagnostics]
    assert {"ARC013", "ARC042"} <= codes
    script = (out / "game" / "script.rpy").read_text("utf-8")
    assert "label start" in script
    assert (out / "game" / "options.rpy").exists()
    assert (out / "game" / "images" / "secret.png").read_bytes() == PNG
    manifest = json.loads((out / ".rpa2src" / "manifest.json").read_text("utf-8"))
    assert manifest["plugins"][0]["name"] == "test-game"
    rec = next(f for f in manifest["files"] if f["path"] == "game/images/secret.png")
    assert rec["decoded_by"] == "test-game"
    assert (out / "PLUGIN.txt").read_text() == f"{len(manifest['files'])} files"
    assert "test-game" in (out / ".rpa2src" / "report.md").read_text("utf-8")


def test_failing_hooks(tmp_path: Path, protected: Path) -> None:
    p = tmp_path / "broken.py"
    p.write_text(textwrap.dedent('''
        def archive(f, size, head):
            raise ValueError("nope")

        def post(project, manifest):
            raise ValueError("post")

        def register(reg):
            reg.add_archive_strategy(archive)
            reg.add_post_processor(post)
    '''))
    plugins.load([str(p)], entry_points=False)
    assert "PLG010" in _archive_codes(protected)

    (protected / "game" / "scripts.rpa").unlink()
    res = convert(open_game(protected), ConvertOptions(tmp_path / "out", jobs=1))
    assert "PLG020" in {d.code for d in res.diagnostics}


def test_cli(plugin_file: Path, protected: Path, tmp_path: Path,
             capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--plugin", str(plugin_file), "plugins", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["plugins"][0]["name"] == "test-game"
    assert main(["plugins", "--no-plugins"]) == 0
    assert "no plugins" in capsys.readouterr().err
    assert main(["plugins", "--plugin", str(tmp_path / "nope.py")]) == 1
    assert "PLG001" in capsys.readouterr().err

    out = tmp_path / "cli-proj"
    assert main(["--plugin", str(plugin_file), "-q", "convert", str(protected),
                 "-o", str(out)]) == 0
    assert (out / "game" / "script.rpy").exists()
