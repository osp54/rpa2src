"""``.rpyc`` → ``.rpy`` decompiler (docs/DESIGN.md §5.5).

Ported from unrpyc (MIT); see ``UPSTREAM.md`` for the upstream commit and file mapping.

All functions are pure: no printing, no global state, no subprocesses. They are safe to call
from worker processes; the caller parallelizes.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from io import StringIO
from typing import Any, Literal

from rpa2src.diagnostics import Diagnostic, Level, info, warning
from rpa2src.errors import FormatError, LimitExceeded, UnsafePickleError
from rpa2src.formats.rpyc import read_container
from rpa2src.formats.safepickle import SafeLoadResult, safe_loads

from . import astdump, deobf
from . import scan as _scan
from .errors import DecompileError
from .script import Decompiler
from .translate import Translator, collect_translations
from .util import Options

__all__ = [
    "DecompileError",
    "DecompileOptions",
    "DecompileResult",
    "LoadedScript",
    "ScanInfo",
    "decompile",
    "decompile_rpyc",
    "dump_ast",
    "load_rpyc",
    "scan",
]


@dataclass
class DecompileOptions:
    #: "on" = unrpyc's init-offset heuristic; "auto" = "on" unless ``renpy_version`` is
    #: older than 6.99.10, which has no ``init offset`` statement
    init_offset: Literal["auto", "on", "off"] = "auto"
    #: displayable name -> (statement name, children "0" / "1" / "many")
    sl_custom_names: dict[str, tuple[str, str]] = field(default_factory=dict)
    line_layout: Literal["preserve", "compact"] = "preserve"
    #: rewrite dialogue using ``translate <language>`` blocks found in the script
    translate: str | None = None
    #: try deobfuscation strategies when the container or pickle is not standard
    try_harder: bool = False
    #: replace forbidden pickle globals by inert stubs and emit placeholders for unknown
    #: nodes / guess unknown screen displayables instead of failing
    permissive: bool = False
    #: the engine that will compile the output (the game's version); gates syntax that
    #: older engines do not have. None: assume a current engine
    renpy_version: tuple[int, ...] | None = None
    #: read only this slot of the container (1: as compiled, 2: after static transforms);
    #: None: slot 1, falling back to slot 2
    slot: int | None = None


#: first engine with the ``init offset`` statement
INIT_OFFSET_SINCE = (6, 99, 10)


@dataclass
class LoadedScript:
    meta: dict  # the `data` dict from the pickle (version, key, ...)
    stmts: list  # fake AST nodes
    slot: int  # slot used (1 preferred, 2 fallback)
    diagnostics: list[Diagnostic]


@dataclass
class DecompileResult:
    text: str  # .rpy source
    source_filename: str | None  # raw node.filename of the first statement, as stored
    diagnostics: list[Diagnostic]


@dataclass
class ScanInfo:
    source_filename: str | None
    sl_displayables: dict[str, tuple[str, str]]
    config_settings: dict[str, str]
    uses_custom_loader: list[str]


def _load_diagnostics(loaded: SafeLoadResult) -> list[Diagnostic]:
    diags: list[Diagnostic] = []
    if loaded.python2:
        diags.append(info("RPYC022", "Python 2 pickle (Ren'Py 7 or older)"))
    if loaded.latin1_fallback:
        diags.append(warning("RPYC023", "byte strings that are not UTF-8 were decoded as latin-1"))
    for name in dict.fromkeys(loaded.stubbed):
        diags.append(info("RPYC024", f"game class {name} loaded as an inert stub"))
    for name in dict.fromkeys(loaded.forbidden):
        diags.append(warning(
            "SEC010", f"forbidden global {name} replaced by an inert stub (permissive mode)"))
    return diags


def _validate(value: Any) -> tuple[dict, list]:
    if not (isinstance(value, tuple) and len(value) == 2
            and isinstance(value[0], dict) and isinstance(value[1], list)):
        raise FormatError("rpyc pickle is not a (data, statements) pair", code="RPYC032")
    return value[0], value[1]


def _load_standard(data: bytes, options: DecompileOptions):
    """(slot, loaded pickle, meta, stmts, diagnostics) of a standard container."""
    diags: list[Diagnostic] = []
    container = read_container(data)
    slot, pickled = container.first_pickle(
        prefer=(options.slot,) if options.slot else (1, 2))
    if container.legacy:
        diags.append(info("RPYC021", "legacy RPYC v1 container (no slot table)"))
    if slot != 1 and not options.slot:
        diags.append(warning("RPYC020", f"slot 1 missing, used slot {slot}",
                             hint="slot 2 holds the AST after static transforms"))
    loaded = safe_loads(pickled, permissive=options.permissive)
    meta, stmts = _validate(loaded.value)
    return slot, loaded, meta, stmts, diags


def _load_with_plugins(data: bytes, options: DecompileOptions):
    """Plugin decryptors (DESIGN §5.12): the first that yields a loadable script wins."""
    from rpa2src import plugins

    for name, decrypt in plugins.registry().rpyc_decryptors:
        try:
            new = decrypt(data)
        except Exception:
            continue
        if not new or new == data:
            continue
        try:
            slot, loaded, meta, stmts, diags = _load_standard(new, options)
        except (UnsafePickleError, LimitExceeded):
            raise
        except FormatError:
            continue
        diags.insert(0, info("RPYC042", f"decrypted by plugin {name}"))
        return slot, loaded, meta, stmts, diags
    return None


def load_rpyc(data: bytes, options: DecompileOptions | None = None) -> LoadedScript:
    """Parse the container, pick slot 1 (fallback 2) and safely unpickle the AST."""
    options = options or DecompileOptions()
    try:
        slot, loaded, meta, stmts, diags = _load_standard(data, options)
    except (UnsafePickleError, LimitExceeded):
        raise
    except FormatError as e:
        by_plugin = _load_with_plugins(data, options)
        if by_plugin is not None:
            slot, loaded, meta, stmts, diags = by_plugin
        elif not options.try_harder:
            raise
        else:
            try:
                result = deobf.read_ast(data, permissive=options.permissive)
            except FormatError as e2:
                raise FormatError(f"{e}; --try-harder: {e2}", code=e2.code) from e
            diags = [info("RPYC041", "file is obfuscated; loaded with --try-harder strategies: "
                          + "; ".join(n for n in result.notes
                                      if "success" in n or "round" in n))]
            slot = 1
            loaded = result.loaded
            meta, stmts = _validate(loaded.value)
    diags.extend(_load_diagnostics(loaded))
    return LoadedScript(meta=meta, stmts=stmts, slot=slot, diagnostics=diags)


def _normalize_sl_names(names: dict[str, tuple[str, Any]]) -> dict[str, tuple[str, Any]]:
    out: dict[str, tuple[str, Any]] = {}
    exact: dict[str, tuple[str, Any]] = {}
    for key, (statement, children) in names.items():
        if children in (0, "0"):
            nchildren: Any = 0
        elif children in (1, "1"):
            nchildren = 1
        else:
            nchildren = "many"
        value = (statement, nchildren)
        exact[key] = value
        if key.startswith("store."):
            out.setdefault(key[6:], value)
        if "." in key:
            out.setdefault(key.rsplit(".", 1)[-1], value)
    out.update(exact)
    return out


def _options(options: DecompileOptions, path: str | None) -> Options:
    return Options(
        init_offset=options.init_offset == "on" or (
            options.init_offset == "auto"
            and (options.renpy_version is None
                 or tuple(options.renpy_version) >= INIT_OFFSET_SINCE)),
        sl_custom_names=_normalize_sl_names(options.sl_custom_names),
        compact=options.line_layout == "compact",
        permissive=options.permissive,
        path=path,
    )


def decompile(script: LoadedScript, options: DecompileOptions | None = None) -> DecompileResult:
    """Turn a loaded script back into ``.rpy`` source. ``script`` is not modified."""
    options = options or DecompileOptions()
    source_filename = _scan.first_filename(script.stmts)
    opts = _options(options, source_filename)
    stmts = script.stmts
    if options.translate:
        collected = collect_translations(stmts, options.translate)
        if not collected.dialogue and not collected.strings:
            opts.diag("DEC041", Level.WARNING,
                      f"no translations for language {options.translate!r} in this file")
        translator = Translator(None)
        translator.merge(collected)
        opts.translator = translator
        stmts = copy.deepcopy(stmts)

    out = StringIO()
    decompiler = Decompiler(out, opts)
    try:
        decompiler.dump(stmts)
    except DecompileError:
        raise
    except RecursionError as e:
        raise DecompileError("statement nesting too deep", code="DEC002") from e
    except Exception as e:
        node = ""
        if decompiler.block_stack:
            try:
                current = decompiler.block[decompiler.index]
                node = f" in {type(current).__module__}.{type(current).__name__}"
            except Exception:
                node = ""
        raise DecompileError(
            f"decompilation failed{node} near output line {decompiler.linenumber}: "
            f"{type(e).__name__}: {e}", code="DEC001") from e
    text = out.getvalue()
    if not text.endswith("\n"):
        text += "\n"
    return DecompileResult(text=text, source_filename=source_filename,
                           diagnostics=list(opts.diagnostics))


def decompile_rpyc(data: bytes, options: DecompileOptions | None = None) -> DecompileResult:
    """:func:`load_rpyc` followed by :func:`decompile`; diagnostics of both are merged."""
    script = load_rpyc(data, options)
    result = decompile(script, options)
    result.diagnostics[:0] = script.diagnostics
    return result


def scan(script: LoadedScript) -> ScanInfo:
    """Cheap pass over the AST for the Scan stage (no decompilation)."""
    collected = _scan.collect(script.stmts)
    return ScanInfo(
        source_filename=_scan.first_filename(script.stmts),
        sl_displayables=collected.sl_displayables,
        config_settings=collected.config_settings,
        uses_custom_loader=collected.uses_custom_loader,
    )


def dump_ast(script: LoadedScript, *, comparable: bool = False, no_pyexpr: bool = False) -> str:
    """Human-readable dump of the AST; ``comparable`` removes false differences."""
    return astdump.pformat(script.stmts, comparable=comparable, no_pyexpr=no_pyexpr)


def ast_json(script: LoadedScript, *, comparable: bool = False) -> Any:
    """The AST as JSON-compatible data: objects are ``{"_class": "renpy.ast.Say", ...}``,
    shared or circular references ``{"_ref": "<class>"}``."""
    return astdump.to_json(script.stmts, comparable=comparable)
