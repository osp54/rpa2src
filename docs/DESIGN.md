# rpa2src — architecture and design

> Status: **draft for discussion** · document version 0.2 · 2026-12-03
>
> 0.2: resolved the questions about supporting < 6.18 (no), the main command name
> (`convert`) and injection mode (yes, in core — [§5.10](#510-inject--injection-mode)).
>
> Related documents: [CLI.md](CLI.md) — command-line specification,
> [FORMATS.md](FORMATS.md) — Ren'Py formats, checked against the engine source.

## Contents

1. [Goal](#1-goal)
2. [Principles](#2-principles)
3. [Domain](#3-domain)
4. [Key decisions](#4-key-decisions)
5. [Architecture](#5-architecture)
6. [CLI in brief](#6-cli-in-brief)
7. [Testing](#7-testing)
8. [Infrastructure and distribution](#8-infrastructure-and-distribution)
9. [Repository layout](#9-repository-layout)
10. [Roadmap](#10-roadmap)
11. [Open questions](#11-open-questions)

---

## 1. Goal

`rpa2src` turns **the Ren'Py game build a player receives** into **a developer
project**: a folder you can open in the Ren'Py Launcher, run, edit and build again.

**Input** — what the player has: a `MyVN-1.2-pc` folder, `MyVN.app`, an `.apk`, a web
build, or just `game/` with `.rpa`/`.rpyc` files.

**Output:**

- `game/**/*.rpy` — decompiled scripts, **laid out at their original paths** (taken from
  the AST, not from the `.rpyc` names inside an archive);
- assets from all `.rpa` archives at their logical paths (`images/…`, `audio/…`, `gui/…`)
  — the copy the engine actually sees;
- translations in `game/tl/<language>/`, `python-packages/`, fonts and everything else as is;
- `old-game/` with the original `.rpyc` files — so old saves still load after a rebuild;
- `.rpa2src/manifest.json` and a report: where every file came from and what went wrong.

### 1.1 Use cases

| Use case | What matters |
|---|---|
| Translation and localization | exact `translate` blocks, `tl/`, stable dialogue ids |
| Modding | readable code, the project runs, saves stay compatible |
| Recovering your own lost sources | maximum accuracy and a way to check it (`verify`) |
| Research, preservation | completeness, file provenance, `inspect`/`ls` without unpacking |

### 1.2 Non-goals for v1

- Decompiling Python bytecode reliably. A stock engine imports only `.py` from the game
  directory, so a game that ships its modules as bytecode alone runs on a modified engine
  (Summertime Saga). `convert` decompiles such modules with whatever decompiler is
  available (uncompyle6 for Python 2.7, depyo for 3.x and as a fallback, an external
  command, plugins) and keeps a module's source only if the game's own Python compiles it
  back to the same bytecode (`PYC001`); no decompiler is bundled or maintained by rpa2src, and none
  handles every module. The rest stay `.pyc`, and `convert` adds
  `game/!rpa2src_bytecode.rpy`, a `python early` importer for that bytecode (`!` makes it
  the first script loaded), so the project runs in the SDK of the game's own version
  (`PRJ020`).
- Building distributions — the Ren'Py SDK does that. Packaging settings (`build.archive`,
  `build.classify`) are recovered anyway in the decompiled `options.rpy`.
- Copying the engine (`renpy/`, `lib/`) into the project — developers work in the SDK; we
  report which SDK version is needed.
- A GUI. Instead the CLI emits a machine-readable event stream (`--json`) on top of which
  a GUI can be built separately.
- Decrypting a game's own protection schemes **without running it**. The offline pipeline
  only detects such schemes; for them there is a separate, explicitly enabled injection
  mode ([§5.10](#510-inject--injection-mode)) that runs the game itself.
- Ren'Py older than 6.18 — not supported.

---

## 2. Principles

These are invariants: every decision in the code is checked against them.

1. **The project always runs.** If a script fails to decompile, the original `.rpyc` is put
   into `game/` and the game works in the SDK of the same version. The worst outcome is
   "part of the code stayed in `.rpyc`", not "a broken project".
2. **No execution of untrusted code.** `.rpa` indexes and `.rpyc` contents are pickle;
   `pickle.loads` on them means arbitrary code execution. We only use a restricted
   unpickler with an allowlist and fake classes. The only exceptions are enabled
   explicitly: `verify` (compiles the project with the SDK) and injection mode (runs the
   game) — both with a warning.
3. **Full accounting.** Every input object ends up in exactly one category — `written`,
   `fallback`, `skipped`, `shadowed`, `failed` — with a reason. Nothing is lost silently.
4. **Engine semantics.** Which copy of a file is the "real" one is decided by the same
   rules as in `renpy.loader`: disk beats archives, the same archive order,
   case-insensitivity, NFC.
5. **Determinism.** The same input and the same rpa2src version produce byte-identical
   output (except `generated_at` in the manifest; `--reproducible` removes that too).
6. **Streaming.** Memory use doesn't depend on archive size: files are copied as streams,
   archives are never read whole.
7. **Library first.** All logic lives in an importable package with a typed API. The CLI
   is a thin layer for argument parsing and rendering.

---

## 3. Domain

In brief; byte layouts and references to engine code are in [FORMATS.md](FORMATS.md).

### 3.1 Distribution forms

| Form | Where `game/` lives | Notes |
|---|---|---|
| PC (Windows/Linux) | `<Name>-<ver>-pc/game/` | next to `Name.exe`, `Name.sh`, `renpy/`, `lib/` — used to detect the version |
| macOS | `<Name>.app/Contents/Resources/autorun/game/` | |
| Android | `.apk`/`.aab` → `assets/x-game/…` | every path component has an `x-` prefix; split APKs have none |
| Web | `game.zip` inside the web build | |
| "Bare" data | any folder with `.rpa`/`.rpyc` | the version is detected from the content only |

### 3.2 What's in `game/`

| File | What it is | What we do |
|---|---|---|
| `.rpa` (+ `.rpi` for v1) | archive: header, raw data, zlib(pickle) index | index it and mount it into the VFS |
| `.rpyc` / `.rpymc` | compiled script: zlib(pickle(AST)) in slots | decompile to `.rpy` / `.rpym` |
| `.rpy` / `.rpym` / `*_ren.py` | source, sometimes left in by the developer | check against the `.rpyc`; if it matches, use the original (it has comments) |
| `images/`, `audio/`, `gui/`, fonts, video | assets | copy byte for byte |
| `tl/<lang>/` | translations (also `.rpyc`) | decompile as usual |
| `python-packages/`, `*.py` | Python modules | copy; `.pyc`/`.pyo` without source — `PRJ020` and an importer (below) |
| `script_version.txt` | the Ren'Py version of the build; turns on compatibility mode (`00compat.rpy`) | **keep it**, otherwise the game behaves differently in a newer SDK |
| `cache/`, `*.rpyb` | bytecode and shader caches | skip |
| `saves/`, `log.txt`, `traceback.txt`, `errors.txt` | player data | always skip |

### 3.3 Ren'Py versions

| Ren'Py | Python | Support level |
|---|---|---|
| 8.x | 3 | Tier 1 |
| 7.x | 2.7 | Tier 1 |
| 6.18 – 6.99 | 2.7 | Tier 2: round-trip, `verify` and injection tested with the 6.18.3 and 6.99.14 SDKs in CI, including SL1 screens (`screen 1 …`, only with an explicit language number) |
| < 6.18 | 2 | **not supported** (decided): `inspect` shows the version, `convert` stops with `VER010` and points to unrpyc's `legacy` branch |

The version is needed to pick a **profile**: the set of fake AST classes, `init offset`
rules, SL1 or SL2, string encoding in py2 pickles, archive discovery rules. What the
decompiler writes must also compile on that engine: `init offset` (6.99.10+) is only
reconstructed for games made with an engine that has it.

---

## 4. Key decisions

### D1. Language: Python ≥ 3.11

| Criterion | Python | Rust | Go |
|---|---|---|---|
| Pickle with Ren'Py classes | standard `Unpickler` with an overridden `find_class` — complete and safe | own pickle VM: `serde-pickle` can't handle arbitrary classes and `REDUCE` the way we need | `gopickle` — partially |
| Decompiler | port unrpyc (MIT, years of fixes for Ren'Py versions) | rewrite everything from scratch | same |
| Python AST (SL1, expressions) | the `ast` module out of the box | own parser and printer | same |
| Extraction speed | disk-bound; streaming + thread pool ≈ disk speed | faster, but the disk eats the gain | faster |
| Distribution to non-programmers | PyPI + PyInstaller binary (~15–25 MB) | a single static binary | a single binary |
| Contributors | the Ren'Py modding community writes Python | a narrow circle | a narrow circle |

**Decision: Python 3.11+.** The most expensive and riskiest part, the decompiler, exists
only in Python and is tied to Ren'Py's pickle and AST semantics, which are most naturally
reproduced in Python itself. Extraction speed is bound by the disk, not the language.

Why 3.11 specifically: `tomllib` for dependency-free config, noticeably faster than 3.10,
`add_note()` for diagnostics. Support for 3.10 ended in October 2026.

**When to revisit:** if profiling shows a hot spot that streaming can't fix (e.g. bulk XOR
or scanning during deobfuscation), that piece moves into an optional native extension
(Rust + PyO3) behind the same interface. The architecture doesn't change.

### D2. Decompiler: our own module, ported from unrpyc

[unrpyc](https://github.com/CensoredUsername/unrpyc) (MIT) is the reference: Ren'Py
6.18–8.x on Python 3, ATL, SL1/SL2, translate, testcase, `--try-harder`. Options:

- **(a) run it as an external process** — no control over diagnostics, paths, profiles;
- **(b) write from scratch** — we lose years of fixes for specific Ren'Py versions;
- **(c) port it into `rpa2src.decompile` with attribution** and rebuild it around our
  architecture: version profiles, structured diagnostics, two-pass mode, a writer with a
  line map.

**Decision: (c).** MIT is compatible with our MIT. `THIRD_PARTY_NOTICES.md` records the
unrpyc copyright and the commit the port was made from; upstream fixes are carried over
by hand from its changelog.

### D3. Archives: our own code

RPA formats are simple (≈300 lines). unrpa is licensed under **GPL-3.0**, so we **do not
copy** its code — this project is MIT. We implement from the `renpy/loader.py` source
(MIT) and our own tests; unofficial variants from sample files.

### D4. Safe unpickling and isolation

- `SafeUnpickler(pickle.Unpickler)`: `find_class` returns only fake classes from the
  profile's registry. Anything outside the allowlist is error `SEC001`; with
  `--permissive`, an inert stub recorded in the report. `persistent_load` is forbidden.
- zlib is decompressed through `decompressobj` with a size limit (zip-bomb protection).
- Decompilation runs in a process pool with a per-file timeout: a pathological file can't
  hang or crash the whole run.

### D5. Zero runtime dependencies

Stdlib only: `zlib`, `pickle`, `struct`, `zipfile`, `tarfile`, `tomllib`, `argparse`,
`concurrent.futures`, `hashlib`. This makes a single-binary build easier, makes auditing
easier, and works in any environment. The progress bar and colors are a small renderer of
our own (≈200 lines); `NO_COLOR` is respected. Anything optional (e.g. `.7z` input) goes
through plugins.

### D6. Save compatibility via `old-game/`

Ren'Py gives every statement a name; saves and rollback depend on these names. When
compiling a `.rpy`, the engine pulls the old names from `old-game/<file>.rpyc` and from
the `.rpyc` next to the source (`Script.load_file` → `merge_names`). So the original
`.rpyc` files go into `old-game/` (or next to the `.rpy` for versions without this
mechanism). After a rebuild, players' old saves keep loading. Controlled by `--names`.

### D7. Protections and obfuscation: strategies

The standard path is strict and fast. For non-standard headers and slots there is a set of
strategies (similar to unrpyc's `--try-harder`): each is a separate function that must
validate its own result. New strategies are added via plugins.

Schemes where the game decrypts files with its own code (`config.file_open_callback`, its
own archive handlers, replaced engine functions) are **detected** by the offline pipeline
— after decompilation that code is visible — and reported with the location and a
`--inject` hint. Injection mode decrypts them: the game hands over the data through its
own loader ([§5.10](#510-inject--injection-mode)). Strategies and injection complement
each other: strategies work without running the game, injection is for when strategies
aren't enough.

### D8. Injection mode: in core, data capture only

Decided to put it in core rather than in a plugin: captured data has to plug into the VFS
and `convert` the same way archives do, and the plugin API would have to expose too much
for that.

The key difference from `un.rpyc`: **the injected code doesn't decompile anything**. It
only asks the game for its scripts and files through the game's own functions and stores
them in the standard format; our regular offline decompiler does the decompiling. So:

- there is one decompiler, without a split between Python 2 (Ren'Py 6/7) and Python 3
  (Ren'Py 8) versions;
- the injected code is small (≈150 lines in the common py2/py3 subset) and readable;
- all checks, diagnostics and the report are the same as for a regular `convert`.

---

## 5. Architecture

### 5.1 Layers

```
┌──────────────────────────────── rpa2src.cli ─────────────────────────────────┐
│     argparse · progress (TTY) · --json (NDJSON) · exit codes · drag&drop     │
└──────────────────────────────────────┬───────────────────────────────────────┘
                                       │
┌──────────────────────────────── rpa2src.api ─────────────────────────────────┐
│   open_game() · convert() · extract() · decompile() · inject() · verify()    │
└──────────────────────────────────────┬───────────────────────────────────────┘
       ┌───────────┬───────────┬───────┴─────┬─────────────┬────────────┐
       ▼           ▼           ▼             ▼             ▼            ▼
    probe        vfs       pipeline      decompile      project    verify, inject
  which game,   disk +    plan, jobs,    rpyc → AST →   tree,      run the SDK
  version,      archives, execution,     .rpy           manifest,  or the game:
  profile       dump,     journal                       report     AST diff,
                overlay                                            dump capture
       │           │           │             │
       └───────────┴─────┬─────┴─────────────┘
                         ▼
                      formats ◄──── deobf ◄──── plugins
       rpa, rpyc container, SafeUnpickler, safe zlib
       (pure parsers over BinaryIO, no side effects)
```

Dependencies only point down. `formats` knows nothing about the file system, the CLI or
progress — these are pure parsers over `BinaryIO`, easy to test and fuzz.

### 5.2 The `convert` pipeline

```
input ─► Locate ─► Probe ─► Mount ─► Scan ─► Plan ─► Execute ─────────► Assemble ─► (Verify)
         which     platf.,  VFS:     cheap    jobs    ├ assets: threads,  tree,
         path      version, disk +   AST      and     │   stream, sha256  old-game,
                   profile  archives pass     confl.  └ scripts:          manifest,
                                                        processes         report, git
```

The **Scan** stage exists because some rules are defined by the game's own code. It is a
fast pass over the AST of all scripts (no text generation) that collects:

- `config.force_archives`, `config.renamed_files`, `config.file_open_callback` — they
  affect which copies of files the engine sees, and signal a custom protection;
- `renpy.register_sl_displayable(...)` — user-defined screen elements, without which
  `screen` can't be decompiled correctly (see [§5.5](#55-decompile--rpyc--rpy));
- source paths from `node.filename` — to find name conflicts up front.

Each stage publishes events (`StageStarted`, `Progress`, `ItemDone`, `Diagnostic`,
`Summary`) to a bus; the CLI renders them, `--json` serializes them as is.

### 5.3 probe — identifying the game

**Locate**: path → `GameRoot`. Understands `.exe`/`.sh` (takes the folder), `.app`,
`.apk`/`.aab`/`.zip`/`.tar.*` and web build folders, `game/` or any folder inside a game
(walks up to the root), single `.rpa` and `.rpyc` files.

Packed distributions are **staged** (`probe/stage.py`): only the game's part — `game/`
(from `assets/x-game/` with the `x-` prefixes stripped, or `assets/game/` in split APKs),
the engine's version files and the `lib/` folder names — is unpacked into a private
temporary folder laid out like a PC game, after a free-space check and through the same
path checks as any output; links are not created. A web build's progressive-download
media (`<web>/game/…`, real files next to `game.zip`, which holds placeholders) are merged
in. Everything downstream sees a normal folder; manifests and output names use the path
the user gave (`MyVN.apk` → `MyVN-src`). The copy is removed at exit. Mounting zip
members directly would save the temporary space but would need RPA reading through zip
streams (deflated members aren't seekable); that is left for later.

**Version** — we collect evidence, each piece with its own weight:

| Evidence | Example | Reliability |
|---|---|---|
| `renpy/vc_version.py`, `renpy/__init__.py` (if missing — byte search in `.pyc`/`.pyo`) | `8.3.4.24120703` | high |
| `log.txt` in the root (if the game has been run) | `Ren'Py 7.4.11.2266` | high |
| `script_version.txt` | `(7, 4, 11)` | medium |
| `lib/py2-*`, `lib/py3-*`, `lib/python2.7` | Python generation | medium |
| `.rpyc` content: set of AST classes and attributes, string types in the pickle | | low, but always available |

The result is `RenpyVersion(major, minor, patch, python=2|3, confidence, evidence=[…])`.
The `--renpy-version` flag overrides detection.

**Profile** is chosen by version: the fake-class registry, attribute renames between
versions, SL1/SL2, `init offset` rules, archive discovery rules. For an unknown version
the nearest profile is used and warning `VER002` is issued.

**Protection fingerprints**: non-standard archive headers, `.rpyc` without
`RENPY RPC2`, unexpected slots, data that doesn't decompress with zlib.

### 5.4 vfs — the game's virtual file system

```python
@dataclass(frozen=True)
class Entry:
    logical: str            # path as Ren'Py sees it: "images/bg park.png"
    raw_name: str | bytes   # as written in the index (for the report)
    size: int
    origin: Origin          # LooseFile(path) | ArchiveMember(archive, segments) | ZipMember(zip, name)

class Source(Protocol):
    id: str                                    # "dir:game", "rpa:game/images.rpa", "apk:base.apk"
    def entries(self) -> Iterable[Entry]: ...
    def open(self, entry: Entry) -> BinaryIO: ...  # a stream; RPA segments and prefix are joined on the fly
```

Sources: `DirSource`, `RpaSource` (v1–v3 and variants), `DumpSource` (output of
injection mode, [§5.10](#510-inject--injection-mode)). Packed distributions reach the VFS
as staged folders (§5.3).

`OverlayVFS` reproduces `renpy.loader`:

1. files on disk beat archives (unless the game sets `config.force_archives`);
2. archives are tried in **descending** name order (`arc_files.sort(reverse=True)`), the
   first one containing the file wins; in new versions archives are found recursively, in
   old ones only at the top of `game/` (this is part of the profile);
3. lookup is case-insensitive with NFC normalization. So collisions like
   `BG.png`/`bg.png` are found up front — on Windows and macOS those files would
   overwrite each other;
4. losing copies get the `shadowed` status with the winner recorded; `--keep-shadowed`
   keeps them in `.rpa2src/shadowed/`.

`SafePath` turns a logical path into an on-disk path. It rejects or renames `..`,
absolute paths, `C:`, backslashes, NUL, the names `CON`/`PRN`/`AUX`/`NUL`/`COM1…`, and
trailing dots and spaces. The resulting path must lie inside the output root
(`resolve()` + `is_relative_to`); symlinks are not followed. Every rename is recorded in
the manifest.

### 5.5 decompile — `.rpyc` → `.rpy`

```
bytes ─► Container ─► slot 1 (fallback: slot 2) ─► zlib (limited) ─► SafeUnpickler(profile) ─► (meta, stmts)
      ─► Passes (heuristics) ─► Emitters: script · ATL · SL2 · SL1 · translate · testcase ─► Writer ─► .rpy + diagnostics
```

- **Container** understands RPC2 (slot table) and legacy (the whole file is zlib). Slot 1
  holds the AST *before* static transforms, i.e. closer to the source; slot 2 — after. The
  trailer holds the MD5 of the source; we use it to check that a `.rpy` left in by the
  developer matches the `.rpyc`.
- **Fake classes** (`renpy.ast.*`, `renpy.atl.*`, `renpy.sl2.slast.*`,
  `renpy.screenlang.*`, `renpy.revertable.*`, etc.) are described in the profile. Some are
  specialized (`PyExpr` as a `str` with `filename`/`linenumber`, `PyCode` with `source`),
  and a generic `FakeObject` handles unknown classes and emits a diagnostic.
- **The output file path** comes from `node.filename` (`game/chapters/ch1.rpy`), not from
  the `.rpyc` name in the archive. The developer's absolute paths
  (`C:\Users\dev\MyVN\game\…`) are trimmed to the part after `game/`. If two `.rpyc`
  files claim the same path — diagnostic `DEC005`, the second one gets a suffix. A
  `foo_ren.py` source is written as `foo.rpy` (`_ren.py` has its own syntax).
- **Line numbers are preserved.** Every node has a `linenumber`; the `Writer` inserts
  blank lines so statements land on their original lines where possible
  (`--line-layout preserve|compact`). Tracebacks stay meaningful, and comparing with
  third-party patches and translations is easier.
- **Two-pass mode** (an improvement over unrpyc): the Scan stage collects user-defined SL
  displayables from `renpy.register_sl_displayable(...)`, and screens are decompiled with
  that knowledge. Manual `--sl-displayable` remains as an override.
- **Heuristics** (passes): reconstructing `init offset`, one-line `$`,
  `python early/hide/in store`, `menu` with `set` and arguments, dialogue attributes and
  `id`, `show layer` and `camera`, `translate` blocks, `define`/`default` with a store.
- **Python code** is stored in the AST as source text (`PyCode.source`, `PyExpr`) and is
  recovered verbatim. SL1 (`screen 1`, Ren'Py 6.18–7.x) stores the Python 2 AST of the
  generated `ui.*` calls: it is converted to the standard `ast` module's nodes and printed
  with `ast.unparse` (statements keep their lines; a multi-line expression comes out on
  one line), and the screen statements are rebuilt from the calls (port of unrpyc's
  legacy `screendecompiler.py`). Output is `screen 1 name`, which 6.18+ parse as SL1.
- **Failures are per whole file.** A file either decompiles completely or not at all. On
  failure the original `.rpyc` goes into `game/` (the project runs), the partial output
  goes into `.rpa2src/partial/<path>.rpy` for manual inspection, and a diagnostic with the
  node type and line number goes into the report.

**What is lost irreversibly** (stated in the README and the report): comments;
formatting of Ren'Py syntax; the exact form of code where several syntax variants
produce the same AST; `init offset` is reconstructed heuristically.

### 5.6 deobf — strategies for non-standard formats

```python
class ArchiveStrategy(Protocol):
    name: str
    def probe(self, head: bytes) -> float: ...                  # confidence 0..1 from the first bytes
    def read_index(self, f: BinaryIO, size: int) -> Index: ...  # must validate: offsets inside the file, etc.

class RpycExtractor(Protocol): ...   # where the data is: RPC2 slots, legacy, header scan, zlib-stream scan
class RpycDecryptor(Protocol): ...   # how to strip a layer: zlib, base64, hex, string-escape, XOR…
```

Order: strict strategies first; with `--try-harder`, heuristics. Combinations of
extractors and decryptors are tried with a depth limit; a result is accepted only if it
unpickles into `(dict, list)` with `renpy.ast` nodes. For an RPA with an unknown header:
the index offset is taken from the first line, and the XOR key is derived from the
requirement that every entry's offset and length must fall inside the file; ties are
broken by file signatures and overlaps ([FORMATS.md §1](FORMATS.md#unofficial-variants)).
`RPA-*` variants go through it without `--try-harder`, since their structure is known.

### 5.7 pipeline — planning and execution

- **Plan** is a pure function `(VFS, ScanResult, Options) → Plan`. It is a
  deterministically sorted list of jobs `ExtractAsset | DecompileScript |
  UseOriginalSource | CopyAsIs | Skip(reason)`. `--dry-run` prints the plan and exits.
- **Execute**:
  - assets — a thread pool (I/O releases the GIL). Jobs are grouped by archive and sorted
    by offset to read sequentially (matters on HDDs). Copying uses `os.pread` with a 1 MiB
    buffer; sha256 is computed on the fly;
  - scripts — a process pool (CPU-bound), with a per-file timeout. A worker crash means
    `failed` for one file, not for the whole run;
  - `-j/--jobs` defaults to the number of cores.
- **Atomicity and resume.** Writes go to a temp file, then `os.replace`. A journal of
  completed jobs (`.rpa2src/journal.ndjson`) lets `--resume` continue where it stopped,
  skipping files with matching size and hash.
- **Cancellation.** On Ctrl+C the current files are finished, the manifest and report are
  saved with status `interrupted`, exit code 130.

### 5.8 project — assembling the project

```
MyVN-1.2-pc-src/
├── game/
│   ├── script.rpy  options.rpy  screens.rpy  gui.rpy
│   ├── chapters/ch1.rpy          ← path from the AST
│   ├── images/  audio/  gui/  fonts/  …
│   ├── tl/russian/…
│   ├── python-packages/…
│   ├── script_version.txt         ← kept: compatibility mode
│   └── screens.rpyc               ← fallbacks only, for what didn't decompile
├── old-game/                      ← original .rpyc files: old saves load
├── .rpa2src/
│   ├── manifest.json              ← provenance and sha256 of every file
│   ├── report.md                  ← human-readable report
│   ├── partial/                   ← partial output of failed files
│   ├── stale-sources/             ← outdated .rpy files found in the game
│   └── shadowed/                  ← (--keep-shadowed) shadowed copies
└── .gitignore                     ← standard for Ren'Py: *.rpyc, cache/, saves/, log.txt…
```

Assembly rules:

- **`.rpa` files don't go into the project.** Archives are a build artifact. Packaging
  settings (`build.archive`, `build.classify`) are in the decompiled `options.rpy`, and
  "Build Distributions" in the SDK will build the game the way its author did.
- **Original `.rpy` files from the game** are used instead of decompilation if their MD5
  matches the `.rpyc` trailer (`--prefer-source auto`). An outdated `.rpy` goes to
  `.rpa2src/stale-sources/`, and the decompiled version goes into the project. Ren'Py
  doesn't load `.rpy` files from archives, so sources forgotten there often don't match
  the game.
- **The engine is not copied**; the report says "Open in Ren'Py SDK X.Y.Z".
- `--git`: `git init` and an initial commit "Imported from MyVN 1.2 by rpa2src 0.x" — a
  handy baseline for mod diffs.

A `manifest.json` fragment:

```json
{
  "schema": "rpa2src.manifest/1",
  "tool": {"name": "rpa2src", "version": "0.1.0"},
  "input": {
    "path": "/home/u/Games/MyVN-1.2-pc",
    "platform": "pc",
    "renpy": {"version": "7.4.11", "python": 2, "confidence": "high"}
  },
  "files": [
    {"path": "game/images/bg park.png", "status": "written", "sha256": "…",
     "origin": {"source": "rpa:game/images.rpa", "name": "images/bg park.png"}},
    {"path": "game/chapters/ch1.rpy", "status": "written", "kind": "decompiled",
     "origin": {"source": "rpa:game/scripts.rpa", "name": "ch1.rpyc"}, "diagnostics": []},
    {"path": "game/screens.rpyc", "status": "fallback", "diagnostics": ["DEC031"]}
  ],
  "skipped":  [{"logical": "saves/1-1-LT1.save", "reason": "personal-data"}],
  "shadowed": [{"logical": "gui/textbox.png", "loser": "rpa:game/archive.rpa", "winner": "dir:game"}]
}
```

### 5.9 verify — round-trip check

The only way to prove that decompilation is accurate:

1. take the SDK of the same version: `--sdk PATH` or `--sdk-version X.Y.Z --download`
   (cached in `~/.cache/rpa2src/sdk/`);
2. compile the project with that SDK in a temporary copy;
3. load both ASTs (original and new) with the same safe loader, normalize them (drop
   `linenumber`, `filename`, `name` and bookkeeping fields) and compare structurally;
4. per file, report `identical` (equal including line numbers), `equivalent` (equal once
   line numbers and `PyCode.hashcode`, a hash of the block's indented layout, are ignored) or `differs` with the path to the first difference, e.g.
   `stmts[42].block[3].what`.

The originals come from `--against`, the input recorded in the manifest, or the compiled
scripts kept in `old-game/`, so a project can be verified after the game is gone. The work
copy hard-links large assets instead of copying them; the SDK runs headless with `HOME`
pointed into the work copy, so it does not touch the user's Ren'Py data.

⚠ Compiling with the SDK executes the game's `init` code. `verify` warns about this and
recommends running it in a sandbox or container. Regression tests are built on the same
mechanism ([§7](#7-testing)).

### 5.10 inject — injection mode

**When it's needed.** The game decrypts its files with its own code
(`config.file_open_callback`, its own archive handler, replaced `read_rpyc_data` or
`loads`, a modified engine), and the offline strategies didn't cope. In that case the
offline pipeline doesn't guess; it issues a diagnostic with a `--inject` hint.

**The idea.** Put a small, readable `.rpy` into `game/`. Ren'Py compiles and runs it on
launch, like any mod. By that point the game has already set up its loaders, so the
injected code simply asks it for the files through the standard functions and gets them
already decrypted.

```
rpa2src                                   the game (its process, its Python)
───────                                   ──────────────────────────────────
1. offline analysis: what to ask for ──► <dump>/request.json
2. generates the injector ──────────────► game/zzz_rpa2src_inject.rpy
3. launches the game ───────────────────► init phase: the game's loaders and patches
                                          init 999 python: payload
                                            ├ scripts: read_rpyc_data → loads → dumps
                                            ├ files:   renpy.loader.load(name) → stream
                                            ├ manifest.json, progress.ndjson
                                            └ DONE → os._exit(0)
4. shows progress, waits for DONE ◄─────────┘
5. removes the injector and the .rpyc the game created
6. DumpSource in the VFS → a regular convert
```

**What the payload does** (checked against `renpy/script.py` and `renpy/loader.py`;
details in [FORMATS.md §7](FORMATS.md#7-what-is-available-inside-a-running-game)):

- **Scripts.** For each `(fn, dir)` pair in `renpy.game.script.script_files` (and
  `module_files`) it opens the compiled file the same way the engine does: from an archive
  via `renpy.loader.load`, from disk directly. The slot is read with
  `renpy.game.script.read_rpyc_data` and unpickled with `renpy.script.loads`. If the game
  has replaced any of these functions, the game's versions are called — that's the whole
  point. The result is re-serialized with the engine's own pickler
  (`renpy.compat.pickle.dumps`; protocol 2 on Ren'Py 7, whose module is plain cPickle) and
  written as a standard RPC2 container, which the regular offline decompiler then
  processes with the same `SafeUnpickler`.
- **Fallback: AST from memory** (planned, not in v1). If there are no compiled files (the
  game loads scripts from its own source), `renpy.game.script.namemap` could be captured.
  There's no full per-file statement list after loading — the engine discards
  `all_stmts` to save memory — so the order would be reconstructed from
  `filename`/`linenumber`, and the result marked best-effort (`INJ020`).
- **Files.** For the names in `request.json` (written by rpa2src into the dump folder
  before the launch), the payload reads `renpy.loader.load(name)` — through the game's
  whole `file_open_callbacks` chain — and streams them into the dump. By default
  (`--inject-what auto`) that's what looks encrypted offline (the signature doesn't match
  the extension) plus every file the game sees that the offline pass didn't
  (`renpy.loader.listdirfiles()` minus the known list). No point duplicating gigabytes
  that extract fine anyway. `--inject-what all` takes everything, `scripts` nothing but
  `--inject-include`.
- **Reporting.** `manifest.json` (Ren'Py version from `renpy.version_only`, Python
  version, what was captured, errors) and `progress.ndjson`, which the CLI reads and shows
  as progress.

**Properties.**

- **One-shot.** The payload does nothing if `DONE` already exists. rpa2src removes the
  injector and the `.rpyc` the game created in a `finally` block, including on Ctrl+C.
  `rpa2src inject --remove` cleans up manually after a hard kill.
- **Minimal side effects.** The game closes (`os._exit`) right after the payload, before
  the splash screen and the main menu, so no saves or persistent data are written. The
  launch gets a temporary `HOME`/`APPDATA` inside the dump and no Steam. Before the launch
  rpa2src snapshots what the engine may write into the game folder (`log.txt`,
  `traceback.txt`, `errors.txt`, `game/cache/`, `game/saves/`) and restores it afterwards.
  The game runs headless (SDL dummy drivers) unless `--show-window`.
- **If the game crashes.** The process exits without `DONE` → `INJ010`, and rpa2src
  shows the `traceback.txt` Ren'Py wrote (or the game's console output, kept in the dump's
  `.rpa2src/game-output.txt`); `--inject-timeout` (300 s by default) expires → `INJ011`,
  the game is killed; the payload itself fails → `INJ012` with its traceback. All exit
  with code 5.
- **Compatibility.** The payload code is the common subset of Python 2.7 and 3 (no
  f-strings or annotations) and relies only on APIs present in all supported versions
  (6.18+); differences are handled with `getattr` and fallbacks: engines before the RPC2
  container (6.18 – 6.99.x) have no `read_rpyc_data`, so the payload calls the engine's
  `Script.load_file`, which reads and unpickles a compiled file in one go (and through
  the game's patches of it); `renpy.compat.pickle` is plain cPickle before Ren'Py 8, so
  protocol 2 is passed explicitly; 6.18 runs `python hide:` with separate locals, so the
  payload's helpers import what they use themselves. Tested end to end with the 6.18.3,
  6.99.14, 7.4.11, 8.3.7 and 8.6.2 SDKs.
- **Where it works.** PC (Windows, Linux) and macOS: rpa2src finds the executable itself
  (`<Name>.exe`, `<Name>.sh`, `<Name>.app/Contents/MacOS/<Name>`) and launches the game
  from its root. Not Android or web: that would require rebuilding the APK or the page,
  which is out of scope for v1. If automatic launch isn't possible, `inject --no-launch`
  installs the injector and the user launches the game.
- **Where the dump goes.** With `convert --inject` — into `<project>/.rpa2src/dump/`, so
  the game folder isn't littered. The standalone `inject` command writes to
  `<input>-dump` next to the game by default; `convert` picks such a dump up by itself
  (or via `--dump DIR`).
- **`DumpSource` priority** (`--dump-mode`). `fill` (default): a script from the dump
  replaces the offline one only if the offline one could not be read (`INJ031`); a file
  only if its offline bytes don't match the extension; files only the dump has are
  added. `override`: data from the game wins over everything. In the manifest such files
  have `origin.source = "dump"`.

⚠ This **runs the game** with the user's full privileges — the same as happens when
playing it. rpa2src warns, shows the injector's path (it can be read), asks for
confirmation (`--yes` for automation), and refuses to proceed if the game folder isn't
writable (hint: copy the game elsewhere).

### 5.11 Diagnostics

A single format: code, level, location, message, hint. Codes are grouped by area (like
linters), stable across versions and documented in `docs/diagnostics.md`.

| Prefix | Area | Example |
|---|---|---|
| `IN` | input and its parsing | `IN001` no `game/` folder found |
| `VER` | version and profile | `VER002` version detected with low confidence |
| `ARC` | archives | `ARC010` non-standard header `ALT-1.0` |
| `VFS` | paths and conflicts | `VFS003` unsafe path in index renamed |
| `RPYC` | `.rpyc` container | `RPYC020` slot 1 not found, slot 2 used |
| `DEC` | decompilation | `DEC031` unknown SL displayable `my_bar` |
| `PRJ` | project assembly | `PRJ005` case collision `BG.png` / `bg.png` |
| `INJ` | injection mode | `INJ010` the game exited without producing a dump |
| `SEC` | security | `SEC001` forbidden global `os.system` in pickle |

`--strict` turns warnings into an error (exit code 3).

### 5.12 Plugins

Plugins are loaded through entry points in the `rpa2src.plugins` group (installed as
regular packages) or explicitly with `--plugin path.py` (or `--plugin package.module`).
`rpa2src.contrib` holds plugins that ship with rpa2src but load only when asked for
(`rpa2src.contrib.pylingual`). A plugin is a module with
`register(registry)` (and optionally `NAME`, `VERSION`); `register` adds functions to the
registry:

| Registry method | Called as | Purpose |
|---|---|---|
| `add_archive_strategy` | `fn(f, size, head) -> RpaIndex \| None` | an archive with a header rpa2src does not know; tried before the `--try-harder` heuristic; the index is validated against the file size (ARC013) |
| `add_rpyc_decryptor` | `fn(data) -> bytes \| None` | a compiled script that does not load: return a standard RPC2 or legacy file (RPYC042) |
| `add_sl_displayable` | `(name, displayable, children)` | a creator-defined screen statement, like `--sl-displayable` (explicit flags win) |
| `add_asset_decoder` | `fn(logical, data) -> bytes \| None` | files whose bytes do not match their extension; the result must match it (ARC042) |
| `add_pyc_decompiler` | `fn(path, version) -> str \| None` | Python source for a sourceless `.pyc` (`version` is the bytecode's `(major, minor)`); tried before `--pyc-decompiler` and the built-in decompilers, and kept only if it compiles back to the same bytecode (PYC001) |
| `add_pyc_batch_decompiler` | `fn([(path, version), ...]) -> {path: source}` | a decompiler that is slow to start (a model to load); called once, after all the others, with the modules none of them got right; same check |
| `add_post_processor` | `fn(project_dir, manifest)` | after `convert` assembled the project: formatter, asset conversion, a custom report |

```python
# mygame.py: rpa2src --plugin mygame.py convert ~/Games/MyVN-1.0-pc
NAME = "my-game"

def decrypt(data):
    if data.startswith(b"MYGAME"):
        return bytes(b ^ 0x42 for b in data[6:])
    return None

def register(reg):
    reg.add_rpyc_decryptor(decrypt)
```

Decompilation runs in worker processes: they load the same plugins again (file paths and
entry points, not objects), so a plugin must be importable on its own. A plugin is
executable code with the user's privileges. `--no-plugins` (or `RPA2SRC_NO_PLUGINS`)
disables installed ones; the active ones are listed by `rpa2src plugins`, in the report
header and in the manifest (`plugins`). New input layouts and engine profiles stay in
rpa2src itself for now: they need changes in more than one stage.

### 5.13 Public API

The top-level `rpa2src` package re-exports the stable names (imported lazily); the full
reference and a runnable example are in [API.md](API.md).

```python
import rpa2src

game = rpa2src.open_game("~/Games/MyVN-1.2-pc")   # Locate + Probe + Mount, writes nothing to disk
with game.vfs.open("script.rpyc") as f:
    print(rpa2src.decompile(rpa2src.load_rpyc(f.read())).text)
result = rpa2src.convert(game, rpa2src.ConvertOptions("MyVN-src", names="old-game"))
assert result.status in ("ok", "partial")
```

Stability: semver for the names in `rpa2src.__all__` and for `rpa2src.plugins`; everything
in subpackages is internal. `tests/unit/test_api.py` pins the list and runs the example in
API.md. The subpackages are named `decompiler` and `injection` so that they never shadow
the functions `rpa2src.decompile` and `rpa2src.inject`.

### 5.14 Security — threat model

| Threat | Mitigation |
|---|---|
| Code execution via pickle in an `.rpa` index or an `.rpyc` | `SafeUnpickler` with an allowlist; `REDUCE` only calls fake classes |
| Path traversal (`../../.bashrc` in an index) | `SafePath`, "inside the root" check, no symlink following |
| Zip bomb, huge index | limits on decompressed size and entry count; offsets and lengths checked against the file size |
| Hanging on a pathological file | worker process with a timeout |
| Leaking player data | `saves/`, `log.txt`, `traceback.txt`, `persistent` are not copied; `--reproducible` removes absolute paths from the manifest |
| Third-party decompilers on game bytecode (`.pyc`) | each module in its own process with a timeout; the game's Python only compiles the result, never runs it; depyo is called as a library because its command line writes files at paths taken from the bytecode |
| Executing game code | only in `verify` and injection mode (explicit flag + confirmation) and in explicitly installed plugins |
| Injection mode modifies the game folder | the injector is readable and one-shot; everything it adds is removed and what the engine writes is restored in `finally`; with `convert --inject` the dump goes into the project, not the game |
| Dump data forged by the game | the dump goes through the same `SafeUnpickler`, `SafePath` and limits as archives |

All format parsers are fuzzed ([§7](#7-testing)).

### 5.15 Performance targets

- Extraction: at least 80 % of `cp` speed on the same disk; memory < 300 MB regardless of
  archive size.
- Decompilation: 1000 `.rpyc` files in under 30 s on 8 cores.
- `inspect` and `ls` on a 20 GB game: < 2 s (only headers and indexes are read).

---

## 6. CLI in brief

Full specification: [CLI.md](CLI.md). Principles:

- verb commands: `inspect`, `convert` (the main one, decided), `extract`, `decompile`,
  `ls`, `cat`, `ast`, `inject`, `verify`, `plugins`;
- `rpa2src <path>` without a command means `convert` — this is how dragging a game folder
  onto `rpa2src.exe` works;
- the game is never launched implicitly: only by `inject` or `convert --inject`;
- stdout is data only, stderr is progress and messages; `--json` gives machine-readable
  output;
- safe defaults: nothing is overwritten without `--if-exists`; output goes next to the
  input by default (`<game>-src`), never inside the input folder;
- exit codes distinguish success, partial success and failure.

---

## 7. Testing

| Level | What | How |
|---|---|---|
| Unit | RPA/RPYC parsers, `SafePath`, overlay order | synthetic files; the tests have their own `.rpa` writer |
| Golden | the decompiler | a corpus of `.rpy` (Ren'Py's MIT-licensed tests, The Question, the tutorial, our own cases) compiled by an SDK matrix (6.99, 7.3, 7.4, 7.5/7.6, 8.0…8.x) → `.rpyc` → decompile → recompile with the same SDK → equal ASTs (the `verify` mechanism) |
| Properties and fuzzing | all parsers | Hypothesis + atheris: on garbage — only our own exceptions, no hangs, no limits exceeded |
| Security | pickle with `os.system`, path traversal, bombs | regression cases |
| Injection | the payload on 7.x and 8.x | test games with their own `file_open_callback`, own archive handler and replaced `loads`, built with the SDK; run headless (`SDL_VIDEODRIVER=dummy`, `SDL_AUDIODRIVER=dummy`); dump → `convert` → the result matches an unprotected copy; after the run the game folder matches the original (except `log.txt`, `cache/`) |
| E2E | `convert` on real free games | a private corpus (not in the repository because of copyright); CI only holds metadata and hashes of expected results |
| Performance | a 5 GB synthetic archive | nightly benchmark, alert on a regression > 20 % |

SDKs are downloaded from renpy.org and cached in CI; `.rpyc` fixtures are generated by a
separate job, not stored in git.

---

## 8. Infrastructure and distribution

- Build: `pyproject.toml` + hatchling, version from git tags (`hatch-vcs`); environment
  via `uv`.
- Quality: `ruff` (lint and format), `mypy --strict` for `formats`, `vfs`, `pipeline`;
  `pytest`.
- CI (GitHub Actions): Linux, Windows, macOS × Python 3.11–3.14; the SDK golden matrix;
  nightly fuzzing.
- Releases: PyPI (trusted publishing) → `uv tool install rpa2src` or
  `pipx install rpa2src`; standalone PyInstaller binaries for win-x64, macOS (arm64, x64)
  and linux-x64 in GitHub Releases — for people without Python.
- CLI message language: English; other languages via gettext (by `LANG` or
  `RPA2SRC_LANG`) once the messages stabilize.

---

## 9. Repository layout

```
rpa2src/
├── pyproject.toml
├── src/rpa2src/
│   ├── __init__.py            public API (re-exports)
│   ├── __main__.py            python -m rpa2src
│   ├── api.py                 open_game / convert / extract / decompile / inject / verify
│   ├── diagnostics.py         codes, levels, message catalog
│   ├── events.py              event bus types
│   ├── plugins.py             registry, entry point loading
│   ├── cli/                   main.py, commands/*.py, render.py (TTY), jsonout.py, dragdrop.py
│   ├── formats/               rpa.py, rpyc.py, safepickle.py, zlibsafe.py
│   ├── vfs/                   entry.py, overlay.py, safepath.py, sources/{dir,rpa,zip,tar,dump}.py
│   ├── probe/                 locate.py, version.py, fingerprints.py
│   ├── profiles/              base.py, renpy6.py, renpy7.py, renpy8.py, fakes/*.py
│   ├── decompiler/           loader.py, writer.py, script.py, atl.py, sl2.py, sl1.py,
│   │                          translate.py, testcase.py, scan.py, passes/*.py
│   ├── deobf/                 archive.py, rpyc.py
│   ├── pipeline/              plan.py, jobs.py, runner.py, journal.py
│   ├── project/               assemble.py, manifest.py, gitignore.py, report/{md,html}.py
│   ├── injection/             payload.rpy (template, py2/py3), run.py (plan, launch, cleanup)
│   └── verify/                sdk.py, compile.py, astdiff.py
├── tests/                     unit/, golden/, fuzz/, e2e/, conftest.py
├── docs/                      DESIGN.md, CLI.md, FORMATS.md, diagnostics.md
├── THIRD_PARTY_NOTICES.md
└── LICENSE                    MIT
```

---

## 10. Roadmap

| Milestone | Contents | Done when |
|---|---|---|
| **M0** Skeleton | pyproject, CI, CLI skeleton, event bus, diagnostics | `rpa2src --version`, CI green on three OSes |
| **M1** Archives | RPA v1–v3, VFS + overlay, `SafePath`; `inspect`, `ls`, `cat`, `extract` | extraction matches `renpy.loader` on synthetic data and on 5+ real games |
| **M2** Decompiler | container, `SafeUnpickler`, profiles 7 and 8, unrpyc port (script, ATL, SL2, translate); `decompile`, `ast` | golden tests for 7.4 and 8.x pass round-trip |
| **M3** convert | Scan, project assembly, `old-game`, manifest, report, `--resume`, `--git` | the project opens and runs in the SDK, the original's saves load |
| **M4** verify | SDK cache, AST diff, golden matrix in CI | `verify` on the corpus: 100 % `identical`/`equivalent` |
| **M5** Coverage | `--try-harder`, unofficial RPA, APK/web/macOS, 6.x profile + SL1, plugins | 6.18.3 / 6.99.14 golden round trips (SL1 included) in CI; zipped, APK and web builds convert and verify |
| **M6** Injection | payload, generator, launch and cleanup, `DumpSource`; `inject`, `convert --inject` | on test games with their own `file_open_callback` and replaced `loads` (7.x and 8.x), `convert --inject` gives the same result as on an unprotected copy |
| **M7** 1.0 | binaries, documentation, API and diagnostic codes frozen | release workflow builds and smoke-tests the wheel and four binaries; `test_api.py` and `test_diagnostic_codes.py` pin the API and the codes; tagging `v1.0.0` publishes |

A payload prototype (running on 7.x and 8.x, launch point, cleanup) is worth doing right
after M2: it tests the key assumption of injection mode, while the rest of the work on it
builds on M1–M3.

---

## 11. Open questions

### Resolved (2026-12-03)

| Question | Decision |
|---|---|
| Support for Ren'Py < 6.18 | no; a clear `VER010` error ([§3.3](#33-renpy-versions)) |
| Injection mode | yes, in core, data capture only ([D8](#d8-injection-mode-in-core-data-capture-only), [§5.10](#510-inject--injection-mode)) |
| Main command name | `convert` |

### Open

1. **Payload launch point.** The highest `init` priority, or a callback after init
   (`config.start_callbacks` or similar)? The payload must be guaranteed to run after all
   of the game's setup — including setup done in unusually late `init` blocks. To be
   settled by a prototype on 7.x and 8.x.
2. **An `.rpyc` variant of the injector.** Needed for games that don't load foreign `.rpy`
   files (`script_filter` and the like). Build it ourselves (version-dependent pickle) or
   wait for real cases?
3. **Injection on Android** — rebuilding and re-signing the APK. Probably not, but worth
   gauging demand.
4. **SDK hash catalog.** Would allow exact version detection and finding engine patches
   (a modified `renpy/` → a diff in `engine-patches/`). Where to store it, how to update it?
5. **Asset conversion** (webp → png, etc.) is not part of core: the project must match the
   original. Is an official plugin needed?
