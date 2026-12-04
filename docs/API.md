# Python API

Everything the command line does is available from Python. The names below, importable
from the top-level `rpa2src` package, are the public API: from 1.0 they follow semantic
versioning (a breaking change needs a new major version). Anything else — subpackages such
as `rpa2src.vfs` or `rpa2src.decompiler`, and names starting with `_` — is internal and may
change in any release. `import rpa2src` is cheap: the names are imported on first use.

The plugin interface (`rpa2src.plugins`) is public too; see [DESIGN §5.12](DESIGN.md#512-plugins).

## Example

```python
from pathlib import Path

import rpa2src

game = rpa2src.open_game(GAME)               # locate + detect version + mount; writes nothing
print(game.title, game.platform, game.renpy.text)

for entry in game.vfs.walk("images/"):       # the files the engine would see, archives merged
    print(entry.logical, entry.size, entry.source_id)

with game.vfs.open("gui/textbox.png") as f:  # a stream; archive segments are joined lazily
    head = f.read(8)

with game.vfs.open("script.rpyc") as f:      # one compiled script
    script = rpa2src.load_rpyc(f.read())
result = rpa2src.decompile(script)
print(result.text.splitlines()[0])
for d in result.diagnostics:
    print(d.format())

converted = rpa2src.convert(game, rpa2src.ConvertOptions(OUT / "project"),
                            sink=lambda event: None)
assert converted.status in ("ok", "partial")

extracted = rpa2src.extract(game, rpa2src.ExtractOptions(
    OUT / "images", selector=rpa2src.Selector(kinds=("image",))))
print(extracted.written, "images")
game.close()                                 # removes the unpacked copy of a zip/apk input
```

## Reference

### Opening a game

| Name | |
|---|---|
| `open_game(path, *, try_harder=False) -> Game` | A game folder, `game/`, an `.exe`/`.sh`/`.app`, a zip/apk/aab/tar or a web build. Reads headers and indexes only. Raises `InputError` (IN0xx) for what is not a game. `try_harder` reads archives with unknown headers heuristically. |
| `Game` | `.title`, `.platform`, `.root` (may be a temporary unpacked copy), `.input_path` (what was given), `.renpy` (`.version` tuple or `None`, `.text`, `.python`, `.confidence`, `.evidence`), `.vfs`, `.close()`. |
| `GameVFS` | `.walk(prefix="") -> Iterator[Entry]`, `.get(name) -> Entry \| None`, `.open(name) -> BinaryIO`, `len()`, `.diagnostics`. Lookups are case-insensitive, like the engine's. |
| `Entry` | `.logical` (path relative to `game/`), `.size`, `.source_id` (`dir:game`, `rpa:game/archive.rpa`, …). |
| `Selector(include=(), exclude=(), kinds=(), archives=())` | Globs over logical paths, file kinds (`image`, `audio`, `video`, `font`, `script`, `translation`, `python`, `data`, `other`) and archive names, as on the command line. |

### Projects and files

| Name | |
|---|---|
| `convert(game, ConvertOptions, sink=None) -> ConvertResult` | The `convert` command. `sink` receives `Event`s (progress, diagnostics). |
| `ConvertOptions(output, ...)` | One field per `convert` option: `if_exists`, `jobs`, `scripts`, `assets`, `prefer_source`, `names`, `keep_shadowed`, `script_version`, `report`, `git`, `dry_run`, `reproducible`, `selector`, `decompile` (a dict of `DecompileOptions` fields), `dump`, `dump_mode`, `auto_dump`, `inject` (`InjectOptions`), `pyc` (`"decompile"` or `"keep"`), `pyc_decompiler` (a command), `pyc_python` (an interpreter or SDK folder). |
| `ConvertResult` | `.status` (`"ok"` or `"partial"`), `.files` (as in the manifest), `.skipped`, `.shadowed`, `.diagnostics`, `.count(status, kind=None)`. |
| `extract(game, ExtractOptions, sink=None) -> ExtractResult` | The `extract` command. |
| `ExtractOptions(output, layout="merged", if_exists="fail", jobs=4, selector=Selector())` | |
| `ExtractResult` | `.status`, `.written`, `.skipped`, `.failed`, `.bytes`, `.files`, `.diagnostics`. |

### Compiled scripts

| Name | |
|---|---|
| `load_rpyc(data: bytes, options=None) -> LoadedScript` | Parses the container and unpickles the AST with the safe unpickler (nothing from the file is executed). Raises `FormatError` (RPYC0xx) or `UnsafePickleError` (SEC0xx). |
| `decompile(script, options=None) -> DecompileResult` | `.text` (the `.rpy` source), `.diagnostics`. Raises `FormatError` (DEC0xx) when a file cannot be decompiled as a whole. |
| `decompile_rpyc(data, options=None) -> DecompileResult` | Both steps. |
| `scan(script) -> ScanInfo` | What a script defines that others need: creator-defined screen statements, `config.*` settings, custom loaders. |
| `dump_ast(script, *, comparable=False) -> str`, `ast_json(script, *, comparable=False)` | The raw AST, as text or JSON-compatible data. |
| `DecompileOptions` | `init_offset`, `sl_custom_names`, `line_layout`, `translate`, `try_harder`, `permissive`, `renpy_version`, `slot`. |

### Verification and injection

| Name | |
|---|---|
| `verify_project(project, sdk, *, against=None, keep_temp=False, timeout=1800) -> VerifyResult` | Recompiles a converted project with a Ren'Py SDK **(runs SDK code)** and compares the ASTs. |
| `open_sdk(path) -> Sdk`, `find_cached(version)`, `download(version)`, `parse_version(text)` | Ren'Py SDKs for `verify_project`. |
| `inject(game, InjectOptions, sink=None) -> InjectResult` | Runs the game with the injector **(runs game code)** and collects a dump for `ConvertOptions(dump=...)`. |

### Errors, diagnostics, events

| Name | |
|---|---|
| `Rpa2SrcError` | Base of everything rpa2src raises on purpose; `.code` (a diagnostic code), `.hint`. Subclasses: `InputError`, `FormatError`, `LimitExceeded`, `UnsafePickleError`. |
| `Diagnostic` | `.code`, `.level` (`Level.INFO/WARNING/ERROR`), `.message`, `.path`, `.line`, `.hint`, `.format()`, `.to_json()`. Codes: [DIAGNOSTICS.md](DIAGNOSTICS.md). |
| `Event` | `.type` (`stage`, `progress`, `item`, `diag`, `summary`, …), `.data`, `.to_json()`: the same stream `--json` prints. |
| `__version__` | |
