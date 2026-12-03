"""The cheap AST pass behind the "Scan" stage (docs/DESIGN.md §5.2, §5.5).

Collects, best effort and without decompiling: user-defined screen language displayables
(``renpy.register_sl_displayable``), assignments to ``config.*`` and signs that the game
installs its own loader (``config.file_open_callback``, ``renpy.loader.archive_handlers``,
replaced engine functions).
"""

from __future__ import annotations

import ast
import re
import textwrap
from collections.abc import Iterator
from typing import Any

from .renpycompat import renpy

#: engine modules whose attributes, when replaced by game code, change how files are loaded
_LOADER_MODULES = ("renpy.loader", "renpy.script", "renpy.game.script")
_LOADER_CONFIG = ("file_open_callback",)
_AUG_OPS = {ast.Add: "+=", ast.Sub: "-=", ast.Mult: "*=", ast.BitOr: "|=", ast.BitAnd: "&=",
            ast.Div: "/=", ast.FloorDiv: "//=", ast.Mod: "%=", ast.Pow: "**="}


def iter_nodes(stmts: list[Any]) -> Iterator[Any]:
    """Yield every statement node, depth first, including nested blocks."""
    stack = list(reversed(stmts))
    seen: set[int] = set()
    while stack:
        node = stack.pop()
        if id(node) in seen:
            continue
        seen.add(id(node))
        yield node
        children: list[Any] = []
        block = getattr(node, "block", None)
        if isinstance(block, list):
            children.extend(block)
        code_block = getattr(node, "code_block", None)
        if isinstance(code_block, list):
            children.extend(code_block)
        entries = getattr(node, "entries", None)
        if isinstance(entries, list):
            for entry in entries:
                if isinstance(entry, tuple) and len(entry) == 2 and isinstance(entry[1], list):
                    children.extend(entry[1])
        if isinstance(node, renpy.ast.Menu):
            for item in getattr(node, "items", None) or ():
                if isinstance(item, tuple) and len(item) == 3 and isinstance(item[2], list):
                    children.extend(item[2])
        stack.extend(reversed(children))


def first_filename(stmts: list[Any]) -> str | None:
    for node in stmts:
        filename = getattr(node, "filename", None)
        if isinstance(filename, str):
            return filename
    return None


def _dotted(node: ast.AST) -> str | None:
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return ".".join(reversed(parts))
    return None


def _config_key(dotted: str | None) -> str | None:
    if dotted is None:
        return None
    for prefix in ("renpy.config.", "store.config.", "config."):
        if dotted.startswith(prefix) and "." not in dotted[len(prefix):]:
            return "config." + dotted[len(prefix):]
    return None


def _loader_target(dotted: str | None) -> str | None:
    if dotted is None:
        return None
    for module in _LOADER_MODULES:
        if dotted.startswith(module + "."):
            return dotted
    return None


def _children_text(value: Any) -> str:
    if value in (0, "0"):
        return "0"
    if value in (1, "1"):
        return "1"
    return "many"


class _Collector:
    def __init__(self) -> None:
        self.sl_displayables: dict[str, tuple[str, str]] = {}
        self.config_settings: dict[str, str] = {}
        self.uses_custom_loader: list[str] = []

    def note(self, message: str) -> None:
        if message not in self.uses_custom_loader:
            self.uses_custom_loader.append(message)

    def config(self, key: str, value: str, where: str) -> None:
        self.config_settings[key] = value
        if key[len("config."):] in _LOADER_CONFIG:
            self.note(f"{key} set at {where}")

    # python source --------------------------------------------------------------------

    def python(self, source: str, filename: str | None, first_line: int) -> None:
        try:
            tree = ast.parse(source)
        except (SyntaxError, ValueError):
            self.python_fallback(source, filename, first_line)
            return

        def where(node: ast.AST) -> str:
            line = first_line + getattr(node, "lineno", 1) - 1
            return f"{filename or '?'}:{line}"

        def text(node: ast.AST) -> str:
            segment = ast.get_source_segment(source, node)
            return segment if segment is not None else ast.unparse(node)

        for node in ast.walk(tree):
            if isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                if node.value is None:
                    continue
                value = text(node.value)
                if isinstance(node, ast.AugAssign):
                    value = f"{_AUG_OPS.get(type(node.op), '?=')} {value}"
                for target in targets:
                    dotted = _dotted(target)
                    key = _config_key(dotted)
                    if key is not None:
                        self.config(key, value, where(node))
                    elif dotted is not None and "archive_handlers" in dotted:
                        self.note(f"{dotted} modified at {where(node)}")
                    elif _loader_target(dotted):
                        self.note(f"{dotted} replaced at {where(node)}")
            elif isinstance(node, ast.Call):
                func = _dotted(node.func)
                if func is None:
                    continue
                if func.endswith("register_sl_displayable"):
                    self.register_sl(node, text)
                elif (func.rsplit(".", 1)[0].endswith("archive_handlers")
                      and func.rsplit(".", 1)[-1] in ("append", "insert", "extend")):
                    self.note(f"{func.rsplit('.', 1)[0]} modified at {where(node)}")
                elif func in ("setattr",) and len(node.args) >= 2:
                    obj = _dotted(node.args[0])
                    if obj in ("config", "renpy.config") and isinstance(
                            node.args[1], ast.Constant) and isinstance(node.args[1].value, str):
                        key = "config." + node.args[1].value
                        if len(node.args) >= 3:
                            self.config(key, text(node.args[2]), where(node))
                    elif obj in _LOADER_MODULES:
                        self.note(f"{obj} attribute replaced at {where(node)}")

    def register_sl(self, node: ast.Call, text: Any) -> None:
        args: dict[str, ast.AST] = {}
        for name, arg in zip(("name", "displayable", "style", "nchildren"), node.args,
                             strict=False):
            args[name] = arg
        for kw in node.keywords:
            if kw.arg:
                args[kw.arg] = kw.value
        name = args.get("name")
        displayable = args.get("displayable")
        if not (isinstance(name, ast.Constant) and isinstance(name.value, str)
                and displayable is not None):
            return
        nchildren: Any = 0
        if "nchildren" in args:
            nc = args["nchildren"]
            nchildren = nc.value if isinstance(nc, ast.Constant) else "many"
        self.sl_displayables[text(displayable)] = (name.value, _children_text(nchildren))

    _RE_CONFIG = re.compile(
        r"^\s*(?:renpy\.|store\.)?config\.(\w+)\s*(=|\+=|\|=|-=)(?!=)\s*(.+?)\s*$")
    _RE_SL = re.compile(
        r"register_sl_displayable\(\s*(['\"])(\w+)\1\s*,\s*([\w.]+)\s*,\s*[^,)]+"
        r"(?:,\s*(?:nchildren\s*=\s*)?(['\"]?)(\w+)\4)?")

    def python_fallback(self, source: str, filename: str | None, first_line: int) -> None:
        # Python 2 code (Ren'Py <= 7) that the py3 parser rejects: line based heuristics.
        for offset, line in enumerate(source.splitlines()):
            where = f"{filename or '?'}:{first_line + offset}"
            m = self._RE_CONFIG.match(line)
            if m:
                value = m.group(3) if m.group(2) == "=" else f"{m.group(2)} {m.group(3)}"
                self.config(f"config.{m.group(1)}", value, where)
            if "archive_handlers" in line:
                self.note(f"renpy.loader.archive_handlers modified at {where}")
            for module in _LOADER_MODULES:
                m2 = re.match(rf"^\s*({re.escape(module)}\.\w+)\s*=(?!=)", line)
                if m2:
                    self.note(f"{m2.group(1)} replaced at {where}")
            for m3 in self._RE_SL.finditer(line):
                self.sl_displayables[m3.group(3)] = (
                    m3.group(2), _children_text(m3.group(5) if m3.group(5) else 0))


def _python_first_line(node: Any, source: str) -> int:
    line = getattr(node, "linenumber", None) or 1
    if source.startswith("\n"):
        return line
    if source.startswith((" ", "\t")):
        # Ren'Py 8.4+: block code is stored indented, starting on the next line
        return line + 1
    return line


def collect(stmts: list[Any]) -> _Collector:
    c = _Collector()
    for node in iter_nodes(stmts):
        filename = getattr(node, "filename", None)
        if isinstance(node, (renpy.ast.Python, renpy.ast.EarlyPython)):
            code = getattr(node, "code", None)
            source = getattr(code, "source", None)
            if isinstance(source, str):
                first = _python_first_line(node, source)
                c.python(textwrap.dedent(source), filename, first)
        elif isinstance(node, renpy.ast.Define):
            store = getattr(node, "store", "store")
            if store in ("store.config", "store.renpy.config"):
                code = getattr(node, "code", None)
                source = getattr(code, "source", None)
                if isinstance(source, str):
                    operator = getattr(node, "operator", "=")
                    value = source if operator == "=" else f"{operator} {source}"
                    where = f"{filename or '?'}:{getattr(node, 'linenumber', '?')}"
                    c.config(f"config.{node.varname}", value, where)
    return c
