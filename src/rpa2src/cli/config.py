"""TOML config (CLI.md §Config): defaults for options, below the command line.

``[global]`` holds global options, ``[<command>]`` that command's options; keys are long
option names with ``_`` for ``-``. Precedence: command line > environment > config >
built-in defaults. The config cannot load plugins or confirm running game code.
"""

from __future__ import annotations

import argparse
import os
import tomllib
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from rpa2src.errors import InputError

ENV = "RPA2SRC_CONFIG"
#: keys that would run code or skip a safety confirmation
FORBIDDEN = {"plugin": "plugins are only loaded from the command line or installed packages",
             "yes": "running game code is only confirmed on the command line",
             "config": "a config cannot include another config",
             "pyc_decompiler": "programs are only named on the command line",
             "pyc_python": "programs are only named on the command line"}
#: options that also have an environment variable, which wins over the config
ENV_OVERRIDES = {"jobs": "RPA2SRC_JOBS", "no_plugins": "RPA2SRC_NO_PLUGINS"}


def config_path(argv: Sequence[str]) -> Path | None:
    """``--config FILE`` from the command line, else ``$RPA2SRC_CONFIG``."""
    for i, a in enumerate(argv):
        if a == "--":
            break
        if a == "--config" and i + 1 < len(argv):
            return Path(argv[i + 1]).expanduser()
        if a.startswith("--config="):
            return Path(a.split("=", 1)[1]).expanduser()
    env = os.environ.get(ENV)
    return Path(env).expanduser() if env else None


def load(path: Path) -> dict[str, Any]:
    try:
        with path.open("rb") as f:
            data = tomllib.load(f)
    except FileNotFoundError:
        raise InputError(f"config file not found: {path}", code="IN060") from None
    except (OSError, tomllib.TOMLDecodeError) as e:
        raise InputError(f"cannot read config {path}: {e}", code="IN060") from e
    for section, values in data.items():
        if not isinstance(values, dict):
            raise InputError(f"config {path}: `{section}` must be a [section]", code="IN061")
    return data


def _subparsers(parser: argparse.ArgumentParser) -> dict[str, argparse.ArgumentParser]:
    for a in parser._actions:
        if isinstance(a, argparse._SubParsersAction):
            return dict(a.choices)
    return {}


def _option(parser: argparse.ArgumentParser, key: str) -> argparse.Action | None:
    flag = "--" + key.replace("_", "-")
    for a in parser._actions:
        if flag in a.option_strings:
            return a
    return None


def given_dests(build_parser: Any, argv: Sequence[str]) -> set[str]:
    """Destinations set explicitly on the command line (parse with no defaults)."""
    parser = build_parser()
    for p in [parser, *_subparsers(parser).values()]:
        for a in p._actions:
            if a.option_strings:
                a.default = argparse.SUPPRESS
        p._defaults.clear()
    ns, _ = parser.parse_known_args(list(argv))
    return set(vars(ns))


def _convert(action: argparse.Action, key: str, value: Any, where: str) -> tuple[str, Any]:
    def bad(expected: str) -> InputError:
        return InputError(f"config {where}: `{key}` must be {expected}, not {value!r}",
                          code="IN061")

    if isinstance(action, (argparse._StoreTrueAction, argparse._StoreFalseAction)):
        if not isinstance(value, bool):
            raise bad("true or false")
        return action.dest, action.const if value else action.default
    if isinstance(action, argparse._StoreConstAction):
        if not isinstance(value, bool):
            raise bad("true or false")
        return action.dest, action.const if value else argparse.SUPPRESS
    if isinstance(action, argparse._CountAction):
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise bad("a count (0, 1, 2, ...)")
        return action.dest, value
    if isinstance(action, argparse._AppendAction):
        items = value if isinstance(value, list) else [value]
        return action.dest, [_one(action, key, v, where) for v in items]
    if type(action) is argparse._StoreAction:
        return action.dest, _one(action, key, value, where)
    raise bad("set on the command line")


def _one(action: argparse.Action, key: str, value: Any, where: str) -> Any:
    if isinstance(value, (dict, list, bool)):
        raise InputError(f"config {where}: `{key}` cannot be {value!r}", code="IN061")
    convert = action.type
    if callable(convert):
        try:
            value = convert(value if convert in (int, float) else str(value))
        except (TypeError, ValueError, argparse.ArgumentTypeError) as e:
            raise InputError(f"config {where}: `{key}`: {e}", code="IN061") from e
    elif not isinstance(value, str):
        value = str(value)
    if action.choices is not None and value not in action.choices:
        choices = ", ".join(map(str, action.choices))
        raise InputError(f"config {where}: `{key}` must be one of {choices}, not {value!r}",
                         code="IN061")
    return value


def _resolve(target: argparse.ArgumentParser, section: str, values: dict[str, Any],
             path: Path) -> list[tuple[str, Any]]:
    where = f"{path} [{section}]"
    out = []
    for key, value in values.items():
        if key in FORBIDDEN:
            raise InputError(f"config {where}: `{key}` is not allowed: {FORBIDDEN[key]}",
                             code="IN061")
        action = _option(target, key)
        if action is None:
            command = "" if section == "global" else f" {section}"
            raise InputError(f"config {where}: unknown option `{key}`", code="IN061",
                             hint=f"see `rpa2src{command} --help`")
        out.append(_convert(action, key, value, where))
    return out


def apply(args: argparse.Namespace, parser: argparse.ArgumentParser, config: dict[str, Any],
          path: Path, given: set[str]) -> None:
    """Fill options not given on the command line from the config.

    Every section is validated, also those of other commands, so typos show up early.
    """
    commands = _subparsers(parser)
    resolved = {}
    for section, values in config.items():
        if section == "global":
            resolved[section] = _resolve(parser, section, values, path)
        elif section in commands:
            resolved[section] = _resolve(commands[section], section, values, path)
        else:
            raise InputError(f"config {path}: unknown section [{section}]", code="IN061",
                             hint="sections: [global] and the command names")
    for section in ("global", str(getattr(args, "command", None) or "")):
        for dest, value in resolved.get(section, []):
            if dest in given or value is argparse.SUPPRESS:
                continue
            env = ENV_OVERRIDES.get(dest)
            if env and os.environ.get(env):
                continue
            setattr(args, dest, value)
