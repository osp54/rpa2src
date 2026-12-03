"""rpa2src: turn a shipped Ren'Py game into a developer project.

The names listed in ``__all__`` are the public API (docs/API.md) and follow semantic
versioning. Everything else, including the subpackages' own names, is internal and may
change in any release. The names are imported on first use, so ``import rpa2src`` is cheap.
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING, Any

__version__ = "0.1.0.dev0"

#: public name -> module that defines it
_EXPORTS = {
    # opening a game
    "open_game": "rpa2src.api",
    "Game": "rpa2src.api",
    "Entry": "rpa2src.vfs.entry",
    "GameVFS": "rpa2src.vfs.overlay",
    # convert / extract
    "convert": "rpa2src.pipeline.convert",
    "ConvertOptions": "rpa2src.pipeline.convert",
    "ConvertResult": "rpa2src.pipeline.convert",
    "extract": "rpa2src.pipeline.extract",
    "ExtractOptions": "rpa2src.pipeline.extract",
    "ExtractResult": "rpa2src.pipeline.extract",
    "Selector": "rpa2src.pipeline.select",
    # compiled scripts
    "load_rpyc": "rpa2src.decompiler",
    "decompile": "rpa2src.decompiler",
    "decompile_rpyc": "rpa2src.decompiler",
    "scan": "rpa2src.decompiler",
    "dump_ast": "rpa2src.decompiler",
    "ast_json": "rpa2src.decompiler",
    "DecompileOptions": "rpa2src.decompiler",
    "DecompileResult": "rpa2src.decompiler",
    "LoadedScript": "rpa2src.decompiler",
    "ScanInfo": "rpa2src.decompiler",
    # verify
    "verify_project": "rpa2src.verify",
    "VerifyResult": "rpa2src.verify",
    "Sdk": "rpa2src.verify",
    "open_sdk": "rpa2src.verify",
    "find_cached": "rpa2src.verify",
    "download": "rpa2src.verify",
    "parse_version": "rpa2src.verify",
    # injection
    "inject": "rpa2src.injection",
    "InjectOptions": "rpa2src.injection",
    "InjectResult": "rpa2src.injection",
    # diagnostics, events, errors
    "Diagnostic": "rpa2src.diagnostics",
    "Level": "rpa2src.diagnostics",
    "Event": "rpa2src.events",
    "Rpa2SrcError": "rpa2src.errors",
    "FormatError": "rpa2src.errors",
    "InputError": "rpa2src.errors",
    "LimitExceeded": "rpa2src.errors",
    "UnsafePickleError": "rpa2src.errors",
}

__all__ = ["__version__", "plugins", *_EXPORTS]


def __getattr__(name: str) -> Any:
    if name in _EXPORTS:
        value = getattr(import_module(_EXPORTS[name]), name)
        globals()[name] = value
        return value
    if name == "plugins":
        return import_module("rpa2src.plugins")
    raise AttributeError(f"module 'rpa2src' has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))


if TYPE_CHECKING:
    from rpa2src import plugins as plugins
    from rpa2src.api import Game as Game
    from rpa2src.api import open_game as open_game
    from rpa2src.decompiler import DecompileOptions as DecompileOptions
    from rpa2src.decompiler import DecompileResult as DecompileResult
    from rpa2src.decompiler import LoadedScript as LoadedScript
    from rpa2src.decompiler import ScanInfo as ScanInfo
    from rpa2src.decompiler import ast_json as ast_json
    from rpa2src.decompiler import decompile as decompile
    from rpa2src.decompiler import decompile_rpyc as decompile_rpyc
    from rpa2src.decompiler import dump_ast as dump_ast
    from rpa2src.decompiler import load_rpyc as load_rpyc
    from rpa2src.decompiler import scan as scan
    from rpa2src.diagnostics import Diagnostic as Diagnostic
    from rpa2src.diagnostics import Level as Level
    from rpa2src.errors import FormatError as FormatError
    from rpa2src.errors import InputError as InputError
    from rpa2src.errors import LimitExceeded as LimitExceeded
    from rpa2src.errors import Rpa2SrcError as Rpa2SrcError
    from rpa2src.errors import UnsafePickleError as UnsafePickleError
    from rpa2src.events import Event as Event
    from rpa2src.injection import InjectOptions as InjectOptions
    from rpa2src.injection import InjectResult as InjectResult
    from rpa2src.injection import inject as inject
    from rpa2src.pipeline.convert import ConvertOptions as ConvertOptions
    from rpa2src.pipeline.convert import ConvertResult as ConvertResult
    from rpa2src.pipeline.convert import convert as convert
    from rpa2src.pipeline.extract import ExtractOptions as ExtractOptions
    from rpa2src.pipeline.extract import ExtractResult as ExtractResult
    from rpa2src.pipeline.extract import extract as extract
    from rpa2src.pipeline.select import Selector as Selector
    from rpa2src.verify import Sdk as Sdk
    from rpa2src.verify import VerifyResult as VerifyResult
    from rpa2src.verify import download as download
    from rpa2src.verify import find_cached as find_cached
    from rpa2src.verify import open_sdk as open_sdk
    from rpa2src.verify import parse_version as parse_version
    from rpa2src.verify import verify_project as verify_project
    from rpa2src.vfs.entry import Entry as Entry
    from rpa2src.vfs.overlay import GameVFS as GameVFS
