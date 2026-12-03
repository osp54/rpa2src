# Ren'Py formats — implementation notes

> The source of truth is the Ren'Py code (MIT): `renpy/loader.py`, `renpy/script.py`,
> `renpy/common/00compat.rpy`. References point to functions rather than line numbers:
> lines change, functions change less often. Everything below was checked against the
> current `master` branch (December 2026) unless stated otherwise.
>
> We **do not copy** unrpa code (GPL-3.0); unrpa is mentioned below only as a source of
> information about which formats exist.

## 1. RPA archives

Common to all versions:

- file data is stored in the archive **uncompressed**;
- the index is `zlib(pickle(dict))`, where `dict` maps `name → [segment, …]`;
- a segment is `(offset, length)` or `(offset, length, prefix)`; `prefix` is bytes to be
  prepended to the data. In py2 indexes `prefix` may be a `str` — Ren'Py encodes it as
  `latin-1`;
- a file almost always has one segment; several segments take the "compatibility path"
  in `load_from_archive`, which joins the data in memory. We join it as a stream.

### RPA-3.0 (Ren'Py 6.x–8.x, the main format)

```
"RPA-3.0 " + <16 hex: index offset> + " " + <8 hex: key> + "\n"
```

`RPAv3ArchiveHandler.read_index`: `offset = int(l[8:24], 16)`, `key = int(l[25:33], 16)`;
the index is read from `offset` to the end of the file; for each segment
`offset ^= key`, `length ^= key`.

### RPA-2.0

```
"RPA-2.0 " + <16 hex: index offset> + "\n"
```

No XOR.

### RPA-1.0

The index is a separate `<stem>.rpi` file (the whole file is `zlib(pickle)`, starting with
`78 9C`); the data is in `<stem>.rpa`.

### Unofficial variants

According to third-party tools, the headers `RPA-3.2`, `RPA-4.0`, `ALT-1.0`, `ZiX-12A`,
`ZiX-12B` occur in the wild, as well as arbitrary ones. Some of them need a loader that
ships with the game (ZiX uses `loader.pyo`). rpa2src does not hard-code any of these
layouts: one generic strategy (`deobf/archive.py`) reads every variant that keeps the
RPA structure — data, then `zlib(pickle(index))` with XORed offsets — whatever the header
line holds:

- the index offset is one of the line's hex fields, and a valid index starts there;
- the key is a field, an XOR of fields, or derived from the data (the first file starts
  right after the header line, possibly after a short padding such as `Made with
  Ren'Py.`): every key that puts all segments inside the data area is a candidate;
- among candidates, the one under which sampled files start with the signature of their
  type and segments don't overlap wins.

It runs automatically for `RPA-*` headers (`ARC011`) and for any header with
`--try-harder` (`ARC012`). Formats whose index itself is encrypted (ZiX) stay `ARC010`:
`--inject` lets the game read them.

Ren'Py itself lets a game register its own format via `renpy.loader.archive_handlers` —
such games become visible after decompilation.

## 2. How the engine finds a file (`renpy.loader`)

`OverlayVFS` has to reproduce this.

1. **Name normalization**: `lower_map[NFC(name.lower())]` — lookup is case-insensitive;
   then `config.renamed_files`.
2. **The `file_open_callbacks` chain** — the first callback that returns a file wins:
   1. `config.file_open_callback` — game code (we don't emulate it, only detect it);
   2. the file system along `config.searchpath` — unless `config.force_archives` is set;
   3. archives — in the order of the `archives` list;
   4. the APK on Android.
3. **Archive order**: `index_archives()` sorts the found archives with
   `arc_files.sort(reverse=True)` on `(stem, ext, path)` — i.e. by **descending** name —
   and on lookup the first archive containing the file wins.
4. **Archive discovery**: in current versions, a recursive walk of every directory in
   `config.searchpath` (`walkdir`), skipping files and folders starting with `.`. In old
   versions, only the top level of `game/`. This is part of the version profile.
5. **APK**: every path component has an `x-` prefix
   (`assets/x-game/x-images/x-bg.png` → `images/bg.png`); split APKs have no prefix.

Consequence: `config.force_archives`, `config.renamed_files` and `config.file_open_callback`
are set by game code, so they must be extracted from the AST (the Scan stage) **before**
deciding which copy of an asset is the "real" one.

## 3. Compiled scripts `.rpyc` / `.rpymc`

### RPYC v2 (`RENPY RPC2`)

```
offset 0       b"RENPY RPC2"                                   10 bytes
offset 10      12-byte entries: uint32 slot, uint32 start, uint32 length
               (struct "III", little-endian on all target platforms)
               up to the entry with slot == 0; the writer reserves 3 entries
...            slot data: zlib(pickle((data, stmts)))
last 16 bytes  MD5 of the source (see below)
```

- **Slot 1** — the AST before static transforms (`Script.static_transforms` →
  `renpy.translation.restructure`). Closer to the source — **we decompile from it**.
- **Slot 2** — the AST after the transforms. The engine reads slot 2 first, then 1. We use
  it as a fallback (diagnostic `RPYC020`).
- `data` — a dict: `version` (script_version), `key` (`"unlocked"` or a key), and in newer
  versions also `deferred_parse_errors` and `expressions`.
- `stmts` — a list of `renpy.ast.*` nodes; each has `filename`, `linenumber`, `name`.

### RPYC v1 (legacy)

The whole file is `zlib(pickle((data, stmts)))`, with no header and no slots. Ren'Py 6.18
writes this format (followed by the MD5 below); RPC2 replaced it during 6.99.

### The trailing MD5

`Script.load_file` writes `md5(<.rpy bytes> + RPYC_MAGIC)`. `RPYC_MAGIC` is a constant the
Ren'Py developers change to force recompilation (in current `master` it is
`b"_2026-08-05"`). Other versions use other values (old ones may not have it at all), so
we keep a table of known values per version. If the MD5 matches none of them, we compare
ASTs instead (the `verify` mechanism).

Use: deciding whether a `.rpy` found in the game matches its `.rpyc`
(`--prefer-source`).

### `_ren.py`

`foo_ren.py` compiles to `foo.rpyc` (not `foo_ren.rpyc`). `_ren.py` has its own syntax
(Python with `"""renpy` blocks), so the decompiled output for such a file is written as
`foo.rpy`, and the report says so.

### Statement names and `old-game/`

When compiling a `.rpy`, `Script.load_file` calls `merge_names` with the AST from
`old-game/<fn>c` and from `<fn>c` next to the source. So original `.rpyc` files placed in
`old-game/` preserve statement names — and therefore save and rollback compatibility
after a rebuild.

## 4. Pickle inside `.rpa` and `.rpyc`

- Ren'Py 8 — Python 3 pickle; Ren'Py ≤ 7 — Python 2 pickle (protocol 2). Py2 `str` values
  arrive as `bytes` when loaded in Python 3: we decode UTF-8 and fall back to `latin-1`
  with a diagnostic.
- Classes arrive via `GLOBAL`/`STACK_GLOBAL` (`renpy.ast Say`, etc.) → `find_class`
  returns a fake class from the profile. Py2 module names are mapped to py3
  (`copy_reg` → `copyreg`, `__builtin__` → `builtins`).
- Engine containers (`renpy.revertable.RevertableList/Dict/Set`, in old versions
  `renpy.python.Revertable*`) are mapped to the built-in `list`/`dict`/`set`.
- Anything outside the allowlist is error `SEC001` (or an inert stub with `--permissive`).

## 5. Version detection

Ren'Py older than 6.18 is not supported: such a version is detected and reported
(`VER010`), but the pipeline stops.

| Source | What we extract |
|---|---|
| `renpy/vc_version.py`, `renpy/__init__.py` | version string / `version_tuple`. If only `.pyc`/`.pyo` exist, search the bytes for the version string with a regex |
| `log.txt` in the root | a line like `Ren'Py 7.4.11.2266` |
| `game/script_version.txt` | a tuple literal (`ast.literal_eval`), e.g. `(7, 4, 11)` |
| `lib/` | `py2-*` / `py3-*` / `python2.7` → Python generation |
| `.rpyc` | the set of AST classes and attributes, string types in the pickle |

## 6. `script_version.txt`

`00compat.rpy` reads it with `ast.literal_eval` and calls
`_set_script_version(version)`, which turns on the behaviour of older engine versions. If
the project is opened in a newer SDK without this file, the game's behaviour may change —
so the file is kept by default (`--script-version keep`).

Side effect: the presence of `script_version.*` disables automatic script backups
(`Script.choose_backupdir`). Worth mentioning in the report for a developer project.

## 7. What is available inside a running game

This is what the injection-mode payload relies on
([DESIGN.md §5.10](DESIGN.md#510-inject--injection-mode)). Everything is called
**through module and object attributes at call time**, not through references saved in
advance: if the game has replaced a function, the payload must end up in the game's
version.

| What | Where | Why |
|---|---|---|
| The game's scripts | `renpy.game.script.script_files` — `(fn, dir)` pairs, `fn` without extension; `dir is None` → the file is in an archive. Filled by `Script.scan_script_files` | what to capture |
| `.rpym` modules | `renpy.game.script.module_files` | the same for modules |
| Opening a compiled file | as in `Script.load_appropriate_file`: `dir is None` → `renpy.loader.load(fn + ".rpyc")`, otherwise the file `dir/fn.rpyc` on disk | the same path the engine takes |
| Reading a slot | `renpy.game.script.read_rpyc_data(f, slot)` → decompressed pickle bytes | honours a replaced container format |
| Unpickling | `renpy.script.loads` (in Ren'Py 8 — from `renpy.compat.pickle`) | honours a replaced pickle layer |
| All files visible to the game | `renpy.loader.listdirfiles(common=False, game=True)` → `(dir, fn)`; `dir is None` → in an archive | for `--what all` |
| Reading a file | `renpy.loader.load(name)` — goes through the whole `file_open_callbacks` chain, including the game's `config.file_open_callback` | decrypted assets |
| Statement names | `renpy.game.script.namemap` — stays in memory | the "AST from memory" fallback |
| Full statement list | `Script.all_stmts` — **discarded** after loading unless lint is running | we don't rely on it |
| Version | `renpy.version_only`, `renpy.version_tuple`, `sys.version_info` | the dump manifest |

The payload serializes the result of `loads` with plain `pickle.dumps(..., protocol=2)`
(readable by both Python 2 and Python 3) and writes a standard RPC2 container with slot 1
and no MD5 trailer. If the AST contains objects of the game's own classes (`store.*`, e.g.
in user-defined statements), they end up in the pickle by name — the offline
`SafeUnpickler` turns them into inert stubs.
