"""Zip-based inputs: zipped PC builds, Android APK/AAB, web builds."""

from __future__ import annotations

import marshal
import zipfile
from pathlib import Path

import pytest

from rpa2src.api import open_game
from rpa2src.errors import InputError
from rpa2src.injection import InjectOptions, inject
from rpa2src.pipeline.convert import ConvertOptions, convert


def _files(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes()
            for p in sorted(root.rglob("*")) if p.is_file()}


def _zip(path: Path, members: dict[str, bytes]) -> Path:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in members.items():
            z.writestr(name, data)
    return path


def _logicals(game) -> list[str]:  # type: ignore[no-untyped-def]
    return [e.logical for e in game.vfs.walk()]


def test_zipped_pc_build(game_root: Path, tmp_path: Path) -> None:
    files = {f"{game_root.name}/{k}": v for k, v in _files(game_root).items()}
    files[f"{game_root.name}/lib/py2-linux-x86_64/python"] = b"\x7fELF"
    z = _zip(tmp_path / "MyVN-1.0-pc.zip", files)
    folder = open_game(game_root)
    game = open_game(z)
    assert game.platform == "zip"
    assert game.input_path == z
    assert game.renpy.text == folder.renpy.text == "7.4.11"
    assert _logicals(game) == _logicals(folder)
    assert game.layout.sibling("-src") == tmp_path / "MyVN-1.0-pc-src"
    with game.vfs.open("images/bg park.png") as f:
        assert f.read().endswith(b"ZZWINS")
    # nothing but game/, the engine's version files and lib/ folder names is unpacked
    staged = sorted(p.relative_to(game.root).as_posix() for p in game.root.iterdir())
    assert staged == ["game", "lib", "renpy"]
    assert not any((game.root / "lib").rglob("*.*"))



def test_zipped_compiled_engine(game_root: Path, tmp_path: Path) -> None:
    """A build that ships only the engine's bytecode (Summertime Saga): the version comes
    from renpy/vc_version.pyc, which has to be unpacked."""
    files = {f"{game_root.name}/{k}": v for k, v in _files(game_root).items()
             if not k.startswith("renpy/")}
    pyc = compile("version = '8.5.3.26051504'\nofficial = True\n", "vc_version.py", "exec")
    files[f"{game_root.name}/renpy/vc_version.pyc"] = (
        b"\xcb\r\r\n" + bytes(12) + marshal.dumps(pyc))
    files[f"{game_root.name}/renpy/ast.pyc"] = b"\xcb\r\r\n" + bytes(12)
    game = open_game(_zip(tmp_path / "compiled.zip", files))
    assert game.renpy.text == "8.5.3"
    assert game.renpy.confidence == "high"
    assert game.renpy.evidence[0].source == "renpy/vc_version.pyc"
    assert sorted(p.name for p in (game.root / "renpy").iterdir()) == ["vc_version.pyc"]

def _apk_members(game_root: Path, x: bool) -> dict[str, bytes]:
    out = {"AndroidManifest.xml": b"<manifest/>", "lib/arm64-v8a/libmain.so": b"\x7fELF",
           "classes.dex": b"dex"}
    for rel, data in _files(game_root / "game").items():
        if x:
            rel = "/".join("x-" + p for p in rel.split("/"))
            out[f"assets/x-game/{rel}"] = data
        else:
            out[f"assets/game/{rel}"] = data
    return out


@pytest.mark.parametrize("x", [True, False], ids=["x-prefixed", "plain"])
def test_apk(game_root: Path, tmp_path: Path, x: bool) -> None:
    apk = _zip(tmp_path / "MyVN-1.0.apk", _apk_members(game_root, x))
    game = open_game(apk)
    assert game.platform == "android"
    assert game.title == "MyVN-1.0"
    assert _logicals(game) == _logicals(open_game(game_root))
    assert game.renpy.text == "7.4.11"  # from script_version.txt

    out = tmp_path / "proj"
    res = convert(game, ConvertOptions(out, scripts="keep-rpyc"))
    assert (out / "game" / "images" / "bg park.png").read_bytes().endswith(b"ZZWINS")
    assert res.diagnostics is not None
    with pytest.raises(InputError) as exc:
        inject(game, InjectOptions(tmp_path / "dump"))
    assert exc.value.code == "INJ004"


def test_aab_base_module(game_root: Path, tmp_path: Path) -> None:
    members = {f"base/{k}": v for k, v in _apk_members(game_root, True).items()}
    game = open_game(_zip(tmp_path / "MyVN.aab", members))
    assert game.platform == "android" and game.vfs.get("gui/textbox.png") is not None


def test_web_build(game_root: Path, tmp_path: Path) -> None:
    web = tmp_path / "MyVN-1.0-web"
    web.mkdir()
    (web / "index.html").write_text("<html></html>")
    files = {f"game/{k}": v for k, v in _files(game_root / "game").items()}
    # progressive download: the real image lives next to game.zip, a placeholder inside
    real = files.pop("game/gui/textbox.png")
    files["_placeholders/gui/textbox.png"] = b"placeholder"
    files["game/renpyweb_remote_files.txt"] = b"gui/textbox.png\nimage 10,10\n"
    (web / "game" / "gui").mkdir(parents=True)
    (web / "game" / "gui" / "textbox.png").write_bytes(real)
    _zip(web / "game.zip", files)
    for target in (web, web / "game.zip"):
        game = open_game(target)
        assert game.platform == "web"
        assert game.title == "MyVN-1.0-web"
        assert game.layout.sibling("-src") == tmp_path / "MyVN-1.0-web-src"
        assert _logicals(game) == _logicals(open_game(game_root))
        with game.vfs.open("gui/textbox.png") as f:
            assert f.read() == real


def test_hostile_members_are_skipped(game_root: Path, tmp_path: Path) -> None:
    members = _apk_members(game_root, True)
    members["assets/x-game/../../../evil.txt"] = b"x"
    members["assets/x-game/x-a/x-../x-../x-../x-evil2.txt"] = b"x"
    apk = tmp_path / "evil.apk"
    _zip(apk, members)
    with zipfile.ZipFile(apk, "a") as z:
        link = zipfile.ZipInfo("assets/x-game/x-link.png")
        link.external_attr = (0o120777 << 16)
        z.writestr(link, "/etc/passwd")
    game = open_game(apk)
    assert not (tmp_path / "evil.txt").exists()
    assert game.vfs.get("link.png") is None
    assert all("evil" not in name for name in _logicals(game))


def test_not_a_game(tmp_path: Path) -> None:
    z = _zip(tmp_path / "photos.zip", {"a.jpg": b"\xff\xd8\xff"})
    with pytest.raises(InputError) as exc:
        open_game(z)
    assert exc.value.code == "IN001"
    (tmp_path / "broken.apk").write_bytes(b"not a zip")
    with pytest.raises(InputError) as exc:
        open_game(tmp_path / "broken.apk")
    assert exc.value.code == "IN010"


def test_staging_is_temporary(game_root: Path, tmp_path: Path) -> None:
    files = {f"X/{k}": v for k, v in _files(game_root).items()}
    game = open_game(_zip(tmp_path / "X.zip", files))
    staged = game.root
    assert staged.is_dir()
    game.close()
    assert not staged.exists()


def test_staged_copy_outlives_the_game_object(game_root: Path, tmp_path: Path) -> None:
    import gc

    from rpa2src.vfs.overlay import mount

    apk = _zip(tmp_path / "MyVN.apk", _apk_members(game_root, True))
    game_dir = open_game(apk).layout.game_dir
    assert game_dir is not None
    gc.collect()
    with mount(game_dir).open("gui/textbox.png") as f:
        assert f.read().endswith(b"LOOSE")


@pytest.mark.parametrize("ext,mode", [(".tar.bz2", "w:bz2"), (".tar.gz", "w:gz"),
                                      (".tar", "w")])
def test_tarred_linux_build(game_root: Path, tmp_path: Path, ext: str, mode: str) -> None:
    import os
    import tarfile

    t = tmp_path / f"MyVN-1.0-linux{ext}"
    with tarfile.open(t, mode) as tf:
        tf.add(game_root, arcname="MyVN-1.0-linux")
        link = tarfile.TarInfo("MyVN-1.0-linux/game/evil.png")
        link.type = tarfile.SYMTYPE
        link.linkname = "/etc/passwd"
        tf.addfile(link)
    game = open_game(t)
    assert game.platform == "tar" and game.title == "MyVN-1.0-linux"
    assert game.layout.sibling("-src") == tmp_path / "MyVN-1.0-linux-src"
    assert game.renpy.text == "7.4.11"
    assert _logicals(game) == _logicals(open_game(game_root))
    assert not any(os.path.islink(p) for p in game.root.rglob("*"))
