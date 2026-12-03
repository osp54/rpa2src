"""Security tests for rpa2src.formats.safepickle: nothing outside the allowlist may run."""

from __future__ import annotations

import io
import os
import pickle
import pickletools
from pathlib import Path

import pytest

from rpa2src.errors import FormatError, UnsafePickleError
from rpa2src.formats.safepickle import (
    PLAIN_REGISTRY,
    FakeIgnore,
    FakeStrict,
    safe_loads,
)


def _global(module: str, name: str) -> bytes:
    return b"c" + module.encode() + b"\n" + name.encode() + b"\n"


def _v(text: str) -> bytes:
    """Protocol-0 UNICODE opcode, escaped like pickle does (Windows paths contain \\U)."""
    escaped = text.replace("\\", "\\u005c").replace("\n", "\\u000a")
    return b"V" + escaped.encode("raw-unicode-escape") + b"\n"


def _reduce_call(module: str, name: str, *args: str) -> bytes:
    """Protocol-0 pickle that calls module.name(*args) through GLOBAL + REDUCE."""
    body = b"".join(_v(a) for a in args)
    return _global(module, name) + b"(" + body + b"tR."


@pytest.fixture
def canary(tmp_path: Path) -> Path:
    return tmp_path / "pwned"


@pytest.mark.parametrize(
    ("module", "name", "make_args"),
    [
        ("os", "system", lambda p: [f"touch {p}"]),
        ("posix", "system", lambda p: [f"touch {p}"]),
        ("subprocess", "getoutput", lambda p: [f"touch {p}"]),
        ("builtins", "eval", lambda p: [f"open({str(p)!r}, 'w').close()"]),
        ("__builtin__", "eval", lambda p: [f"open({str(p)!r}, 'w').close()"]),
        ("builtins", "exec", lambda p: [f"open({str(p)!r}, 'w').close()"]),
        ("builtins", "open", lambda p: [str(p), "w"]),
        ("builtins", "getattr", lambda p: ["x", "y"]),
        ("builtins", "__import__", lambda p: ["os"]),
        ("io", "open", lambda p: [str(p), "w"]),
    ],
)
@pytest.mark.parametrize("permissive", [False, True])
def test_reduce_of_dangerous_global_never_runs(module, name, make_args, permissive, canary):
    data = _reduce_call(module, name, *make_args(canary))
    pickletools.dis(data, out=io.StringIO())  # a well-formed pickle
    if permissive:
        result = safe_loads(data, permissive=True)
        assert f"{module}.{name}" in result.forbidden
        assert isinstance(result.value, FakeIgnore)
    else:
        with pytest.raises(UnsafePickleError) as exc:
            safe_loads(data)
        assert exc.value.code == "SEC001"
        assert f"{module}.{name}" in str(exc.value)
    assert not canary.exists()


def test_stack_global_protocol_4_is_checked(canary):
    class Evil:
        def __reduce__(self):
            return (os.system, (f"touch {canary}",))

    data = pickle.dumps(Evil(), protocol=4)
    with pytest.raises(UnsafePickleError):
        safe_loads(data)
    assert not canary.exists()


def test_inst_and_obj_opcodes_are_checked(canary):
    # INST (protocol 0) instantiates module.name(*args) directly
    inst = b"(" + _v(f"touch {canary}") + b"ios\nsystem\n."
    with pytest.raises(UnsafePickleError):
        safe_loads(inst)
    # OBJ (protocol 1)
    obj = b"(" + _global("os", "system") + _v(f"touch {canary}") + b"o."
    with pytest.raises(UnsafePickleError):
        safe_loads(obj)
    assert not canary.exists()


def test_reconstructor_cannot_smuggle_classes(canary):
    # copyreg._reconstructor(cls, base, state) with a forbidden base
    data = (_global("copy_reg", "_reconstructor") + b"(" + _global("renpy.ast", "Node")
            + _global("os", "system") + _v(f"touch {canary}") + b"tR.")
    with pytest.raises(UnsafePickleError):
        safe_loads(data)
    assert not canary.exists()


def test_persistent_load_is_forbidden():
    with pytest.raises(UnsafePickleError) as exc:
        safe_loads(b"Pfoo\n.")
    assert exc.value.code == "SEC002"
    with pytest.raises(UnsafePickleError) as exc:
        safe_loads(b"Vfoo\nQ.")  # BINPERSID
    assert exc.value.code == "SEC002"


def test_extension_registry_is_not_consulted():
    with pytest.raises(FormatError):
        safe_loads(b"\x80\x02\x82\x01.")  # EXT1 code 1


def test_codecs_encode_is_restricted():
    ok = _global("_codecs", "encode") + b"(V\xe9\nVlatin1\ntR."
    assert safe_loads(ok).value == b"\xe9"
    bad = _global("_codecs", "encode") + b"(Vx\nVrot13\ntR."
    with pytest.raises(FormatError):
        safe_loads(bad)


def test_renpy_classes_become_fakes():
    # renpy.ast.Say instance (NEWOBJ + BUILD with a state dict)
    data = (b"\x80\x02" + _global("renpy.ast", "Say") + b")\x81}(X\x04\x00\x00\x00what"
            b"X\x02\x00\x00\x00hiub.")
    value = safe_loads(data).value
    assert isinstance(value, FakeStrict)
    assert type(value).__module__ == "renpy.ast"
    assert value.what == "hi"


def test_store_classes_are_stubbed():
    data = b"\x80\x02" + _global("store", "MyThing") + b")\x81}X\x01\x00\x00\x00aK\x01sb."
    result = safe_loads(data)
    assert "store.MyThing" in result.stubbed
    assert isinstance(result.value, FakeIgnore)


def test_plain_registry_refuses_renpy():
    data = b"\x80\x02" + _global("renpy.ast", "Say") + b")\x81."
    with pytest.raises(UnsafePickleError):
        safe_loads(data, registry=PLAIN_REGISTRY)


def test_safe_builtins_are_mapped():
    value = {"s": {1, 2}, "f": frozenset([3]), "t": (1, 2.5, 3j), "b": bytearray(b"x")}
    assert safe_loads(pickle.dumps(value, protocol=2)).value == value


def test_python2_strings_utf8_then_latin1():
    utf8 = b"U\x02\xc3\xa9."  # SHORT_BINSTRING 'é' in UTF-8
    result = safe_loads(utf8)
    assert result.value == "é"
    assert result.python2
    assert not result.latin1_fallback

    latin1 = b"U\x02\xe9\xff."
    result = safe_loads(latin1)
    assert result.value == "\xe9\xff"
    assert result.latin1_fallback

    assert safe_loads(latin1, py2_strings="bytes").value == b"\xe9\xff"


def test_garbage_is_a_format_error():
    with pytest.raises(FormatError) as exc:
        safe_loads(b"\x80\x02this is not a pickle")
    assert exc.value.code == "RPYC030"
