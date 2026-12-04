"""Plugins (DESIGN §5.12): extension points for games that need custom knowledge.

A plugin is a Python module (or an installed package exposing an entry point in the
``rpa2src.plugins`` group) with a function ``register(registry)``. It may also define
``NAME`` and ``VERSION``. Example::

    # my_game_plugin.py
    NAME = "my-game"

    def decrypt(data):                     # whole .rpyc file -> standard .rpyc, or None
        if data.startswith(b"MYGAME"):
            return bytes(b ^ 0x42 for b in data[6:])
        return None

    def register(reg):
        reg.add_rpyc_decryptor(decrypt)

Load it with ``rpa2src --plugin my_game_plugin.py convert ...`` (or give the name of an
importable module, such as ``rpa2src.contrib.pylingual``). Installed plugins load
automatically; ``--no-plugins`` turns them off. A plugin is executable code with your
privileges: only use plugins you trust.

Extension points (all optional):

- ``add_archive_strategy(fn)``: ``fn(f, size, head) -> RpaIndex | None`` for archives
  with a header rpa2src does not know; tried before the built-in heuristic.
- ``add_rpyc_decryptor(fn)``: ``fn(data) -> bytes | None`` turns a compiled script that
  does not load into a standard one (RPC2 or legacy zlib).
- ``add_sl_displayable(name, displayable, children="many")``: a creator-defined screen
  statement, like ``--sl-displayable``.
- ``add_asset_decoder(fn)``: ``fn(logical, data) -> bytes | None`` for files whose bytes do
  not match their extension (encrypted assets); returns the decoded bytes.
- ``add_post_processor(fn)``: ``fn(project_dir, manifest)`` after ``convert`` assembled
  the project (formatters, asset conversion, extra reports).
- ``add_pyc_decompiler(fn)``: ``fn(path, version) -> str | None`` turns a game module that
  ships only as bytecode (``.pyc``/``.pyo``; ``version`` is the Python ``(major, minor)``)
  into source. The source is only used if it compiles back into the same bytecode.
- ``add_pyc_batch_decompiler(fn)``: ``fn(files) -> {path: source}`` for a decompiler that
  is slow to start (one that loads a model, say). It is called once, after every other
  decompiler, with the ``(path, version)`` of each module none of them got right.

Plugins are loaded again in worker processes, so they must be importable there (a file
path or an installed package, not an object defined in ``__main__``).
"""

from __future__ import annotations

import contextlib
import importlib.metadata
import importlib.util
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING, Any, BinaryIO

from rpa2src.errors import Rpa2SrcError

if TYPE_CHECKING:
    from rpa2src.formats.rpa import RpaIndex

GROUP = "rpa2src.plugins"

ArchiveStrategy = Callable[[BinaryIO, int, bytes], "RpaIndex | None"]
RpycDecryptor = Callable[[bytes], "bytes | None"]
AssetDecoder = Callable[[str, bytes], "bytes | None"]
PostProcessor = Callable[[Path, dict[str, Any]], None]
PycDecompiler = Callable[[Path, tuple[int, int]], "str | None"]
PycBatchDecompiler = Callable[[list[tuple[Path, tuple[int, int]]]], dict[Path, str]]


class PluginError(Rpa2SrcError):
    code = "PLG001"


@dataclass
class Plugin:
    name: str
    origin: str
    version: str | None = None
    provides: list[str] = field(default_factory=list)

    def to_json(self) -> dict[str, Any]:
        return {"name": self.name, "origin": self.origin, "version": self.version,
                "provides": self.provides}


@dataclass
class Registry:
    archive_strategies: list[tuple[str, ArchiveStrategy]] = field(default_factory=list)
    rpyc_decryptors: list[tuple[str, RpycDecryptor]] = field(default_factory=list)
    sl_displayables: dict[str, tuple[str, str]] = field(default_factory=dict)
    asset_decoders: list[tuple[str, AssetDecoder]] = field(default_factory=list)
    post_processors: list[tuple[str, PostProcessor]] = field(default_factory=list)
    pyc_decompilers: list[tuple[str, PycDecompiler]] = field(default_factory=list)
    pyc_batch_decompilers: list[tuple[str, PycBatchDecompiler]] = field(default_factory=list)
    _current: Plugin | None = None

    def _note(self, what: str) -> str:
        if self._current is None:
            return "api"
        if what not in self._current.provides:
            self._current.provides.append(what)
        return self._current.name

    def add_archive_strategy(self, fn: ArchiveStrategy) -> None:
        self.archive_strategies.append((self._note("archive strategy"), fn))

    def add_rpyc_decryptor(self, fn: RpycDecryptor) -> None:
        self.rpyc_decryptors.append((self._note("rpyc decryptor"), fn))

    def add_sl_displayable(self, name: str, displayable: str, children: str = "many") -> None:
        if children not in ("0", "1", "many"):
            raise ValueError("children must be '0', '1' or 'many'")
        self._note("screen displayable")
        self.sl_displayables[name] = (displayable, children)

    def add_asset_decoder(self, fn: AssetDecoder) -> None:
        self.asset_decoders.append((self._note("asset decoder"), fn))

    def add_post_processor(self, fn: PostProcessor) -> None:
        self.post_processors.append((self._note("post-processor"), fn))

    def add_pyc_decompiler(self, fn: PycDecompiler) -> None:
        self.pyc_decompilers.append((self._note("pyc decompiler"), fn))

    def add_pyc_batch_decompiler(self, fn: PycBatchDecompiler) -> None:
        self.pyc_batch_decompilers.append((self._note("pyc decompiler"), fn))

    def __bool__(self) -> bool:
        return bool(self.archive_strategies or self.rpyc_decryptors or self.sl_displayables
                    or self.asset_decoders or self.post_processors or self.pyc_decompilers
                    or self.pyc_batch_decompilers)


_registry = Registry()
_loaded: list[Plugin] = []
_specs: tuple[tuple[str, ...], bool] = ((), False)
warnings: list[str] = []   # entry-point plugins that failed to load


def registry() -> Registry:
    return _registry


def loaded() -> list[Plugin]:
    return list(_loaded)


def specs() -> tuple[tuple[str, ...], bool]:
    """What to load in a worker process: (plugin files and modules, use entry points)."""
    return _specs


def _register(module: ModuleType | Callable[..., Any], origin: str, default_name: str) -> None:
    register = getattr(module, "register", None)
    if register is None and callable(module) and not isinstance(module, ModuleType):
        register = module
    if not callable(register):
        raise PluginError(f"plugin {origin} has no register(registry) function")
    name = str(getattr(module, "NAME", None) or default_name)
    version = getattr(module, "VERSION", None)
    plugin = Plugin(name, origin, str(version) if version is not None else None)
    _registry._current = plugin
    try:
        register(_registry)
    except Exception as e:
        raise PluginError(f"plugin {name} failed to register: {e!r}") from e
    finally:
        _registry._current = None
    _loaded.append(plugin)


def _load_file(path: Path) -> None:
    if not path.is_file():
        raise PluginError(f"plugin file not found: {path}")
    mod_name = f"rpa2src_plugin_{abs(hash(str(path.resolve())))}"
    spec = importlib.util.spec_from_file_location(mod_name, path)
    if spec is None or spec.loader is None:
        raise PluginError(f"cannot load plugin {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = module
    try:
        spec.loader.exec_module(module)
    except Exception as e:
        raise PluginError(f"plugin {path} failed to import: {e!r}") from e
    _register(module, str(path), path.stem)


def _is_module_name(spec: str) -> bool:
    return (not spec.endswith(".py") and "/" not in spec and "\\" not in spec
            and all(part.isidentifier() for part in spec.split(".")))


def _load_module(name: str) -> None:
    try:
        module = importlib.import_module(name)
    except Exception as e:
        raise PluginError(f"plugin module {name} failed to import: {e!r}") from e
    _register(module, f"module {name}", name.rsplit(".", 1)[-1])


def _spec(p: str) -> str:
    if _is_module_name(p) and not Path(p).exists():
        return p
    return str(Path(p).expanduser().resolve())


def load(paths: tuple[str, ...] | list[str] = (), *, entry_points: bool = True) -> list[Plugin]:
    """Reset the registry and load plugins: installed ones (entry points) and files.

    A file given explicitly that fails is an error (PLG001); an installed plugin that
    fails is skipped and recorded in ``warnings`` (PLG002).
    """
    global _registry, _specs
    _registry = Registry()
    _loaded.clear()
    warnings.clear()
    _specs = (tuple(_spec(p) for p in paths), entry_points)
    if entry_points:
        for ep in importlib.metadata.entry_points(group=GROUP):
            try:
                _register(ep.load(), f"entry point {ep.value}", ep.name)
            except Exception as e:
                warnings.append(f"plugin {ep.name} ({ep.value}) was not loaded: {e}")
    for p in _specs[0]:
        if _is_module_name(p) and not Path(p).exists():
            _load_module(p)
        else:
            _load_file(Path(p))
    return loaded()


def worker_init(paths: tuple[str, ...], entry_points: bool) -> None:
    """ProcessPoolExecutor initializer: the parent's plugins, loaded in the worker."""
    with contextlib.suppress(Rpa2SrcError):  # already reported by the parent
        load(paths, entry_points=entry_points)


def executor_args() -> dict[str, Any]:
    """Extra ProcessPoolExecutor arguments so workers see the same plugins."""
    if not _loaded:
        return {}
    return {"initializer": worker_init, "initargs": _specs}
