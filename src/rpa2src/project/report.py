"""The report in .rpa2src/: report.md (for people) or report.json (for tools)."""

from __future__ import annotations

from collections import Counter
from typing import TYPE_CHECKING, Any

from rpa2src.diagnostics import Level

if TYPE_CHECKING:
    from rpa2src.api import Game
    from rpa2src.pipeline.convert import ConvertResult


def _size(n: int) -> str:
    f = float(n)
    for unit in ("B", "KiB", "MiB", "GiB"):
        if f < 1024:
            return f"{f:.0f} {unit}" if unit == "B" else f"{f:.1f} {unit}"
        f /= 1024
    return f"{f:.1f} TiB"


_LABELS = {
    ("written", "decompiled"): "Scripts decompiled",
    ("written", "original-source"): "Original sources used (verified)",
    ("written", "compiled"): "Compiled scripts kept (--scripts keep-rpyc)",
    ("fallback", "compiled"): "Scripts kept as .rpyc (decompilation failed)",
    ("written", "asset"): "Assets and other files",
    ("written", "decompiled-python"): "Python modules decompiled (verified)",
    ("written", "names"): "Compiled scripts kept for their statement names (saves)",
    ("written", "generated"): "Files added by rpa2src",
    ("failed", ""): "Failed",
}


def render_json(game: Game, result: ConvertResult, names: str) -> dict[str, Any]:
    """The report's content as data (``--report json``); the manifest has every file."""
    from rpa2src import plugins

    rv = game.renpy
    kinds = Counter((f["status"], f.get("kind", "")) for f in result.files)
    return {
        "schema": "rpa2src.report/1",
        "title": game.title,
        "input": {"path": str(game.input_path), "platform": game.platform},
        "renpy": {"version": rv.text if rv.version else None, "python": rv.python,
                  "confidence": str(rv.confidence),
                  "evidence": [{"source": e.source, "value": e.value} for e in rv.evidence]},
        "plugins": [p.to_json() for p in plugins.loaded()],
        "status": result.status,
        "counts": {
            **{f"{status}/{kind or 'other'}": n for (status, kind), n in sorted(kinds.items())},
            "skipped": len(result.skipped),
            "shadowed": len(result.shadowed),
            "bytes_written": sum(f.get("size", 0) for f in result.files
                                 if f["status"] != "failed"),
        },
        "names": names,
        "diagnostics": [d.to_json() for d in result.diagnostics],
        "custom_loaders": list(result.scan.get("custom_loaders", [])),
        "skipped_reasons": dict(Counter(s["reason"] for s in result.skipped)),
    }


def render_markdown(game: Game, result: ConvertResult, names: str) -> str:
    rv = game.renpy
    lines = [
        f"# {game.title} — rpa2src report",
        "",
        f"- Input: `{game.input_path}` ({game.platform})",
        f"- Ren'Py: **{rv.text}** (python {rv.python or '?'}, confidence {rv.confidence})",
    ]
    lines += [f"  - {e.source}: `{e.value}`" for e in rv.evidence]
    from rpa2src import plugins

    for p in plugins.loaded():
        provides = ", ".join(p.provides) or "nothing"
        lines.append(f"- Plugin: **{p.name}** {p.version or ''} ({p.origin}; {provides})")
    if rv.version:
        lines.append(f"- Open the project in **Ren'Py SDK {rv.text}**.")
    lines += ["", "## Summary", "", "| What | Count |", "|---|---|"]
    kinds = Counter((f["status"], f.get("kind", "")) for f in result.files)
    for key, label in _LABELS.items():
        if kinds.get(key):
            lines.append(f"| {label} | {kinds[key]} |")
    total = sum(f.get("size", 0) for f in result.files if f["status"] != "failed")
    lines += [
        f"| Skipped | {len(result.skipped)} |",
        f"| Shadowed copies | {len(result.shadowed)} |",
        f"| Bytes written | {_size(total)} |",
        "",
        f"Statement names: `{names}` — "
        + {"old-game": "original .rpyc files are in `old-game/`, so existing saves keep loading.",
           "inplace": "original .rpyc files sit next to the sources for name merging.",
           "off": "original .rpyc files were not kept; old saves may not load."}.get(names, ""),
    ]
    diags = [d for d in result.diagnostics if d.level != Level.INFO]
    infos = [d for d in result.diagnostics if d.level == Level.INFO]
    if diags or infos:
        lines += ["", "## Diagnostics", ""]
        for d in [*diags, *infos]:
            loc = f" `{d.path}{':' + str(d.line) if d.line else ''}`" if d.path else ""
            hint = f" — hint: {d.hint}" if d.hint else ""
            lines.append(f"- **{d.code}** ({d.level.value}){loc}: {d.message}{hint}")
    if result.scan.get("custom_loaders"):
        lines += ["", "## Custom loaders", ""]
        lines += [f"- {x}" for x in result.scan["custom_loaders"]]
    if result.shadowed:
        lines += ["", "## Shadowed files", "", "| File | Lost copy | Winner |", "|---|---|---|"]
        for s in result.shadowed[:500]:
            lines.append(f"| `{s['logical']}` | {s['loser']} | {s['winner']} |")
        if len(result.shadowed) > 500:
            lines.append(f"| … {len(result.shadowed) - 500} more in manifest.json | | |")
    reasons = Counter(s["reason"] for s in result.skipped)
    if reasons:
        lines += ["", "## Skipped", ""]
        lines += [f"- {r}: {n}" for r, n in sorted(reasons.items())]
    lines += [
        "",
        "## What decompilation cannot recover",
        "",
        "Comments, original formatting, and the exact spelling where several syntaxes compile",
        "to the same AST. `init offset` statements are reconstructed heuristically.",
        "",
    ]
    return "\n".join(lines)
