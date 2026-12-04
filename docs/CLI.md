# rpa2src — CLI specification

> Status: **draft** · matches [DESIGN.md](DESIGN.md) v0.2

## Synopsis

```
rpa2src [global options] <command> [arguments]
rpa2src <path>                     # same as: rpa2src convert <path>
```

| Command | What it does |
|---|---|
| `inspect` | shows what's inside: platform, Ren'Py version, archives, scripts, protections. Writes nothing |
| `convert` | the full pipeline: game → developer project |
| `extract` | unpacks archives without decompiling |
| `decompile` | decompiles `.rpyc`/`.rpymc` into `.rpy`/`.rpym` |
| `ls` | lists the files of the game VFS or of a single archive |
| `cat` | writes one file from the VFS to stdout |
| `ast` | raw AST of an `.rpyc` — for debugging and bug reports |
| `inject` | injection mode: launches the game and captures a dump of what it decrypted itself |
| `verify` | round-trip check of a project against the original game |
| `plugins` | lists installed plugins |

Only `inject` and `convert --inject` launch the game, and always after confirmation. No
other command executes game code.

## Global options

| Option | Default | Description |
|---|---|---|
| `-q, --quiet` | | errors only |
| `-v, --verbose` | | more detail; `-vv` for debugging |
| `--json` | | machine-readable output on stdout ([§JSON](#output-streams-and-json)) |
| `--color {auto,always,never}` | `auto` | respects `NO_COLOR` |
| `--no-progress` | auto when stderr is not a TTY | |
| `-j, --jobs N` | number of cores | parallelism |
| `--config FILE` | `$RPA2SRC_CONFIG` | TOML with defaults ([§Config](#config)) |
| `--log-file FILE` | | full debug-level log |
| `--no-plugins` | | don't load plugins |
| `--plugin FILE\|MODULE` | | load a plugin from a file or an importable module (repeatable; **executes code**) |
| `-h, --help`, `--version` | | |

## What `<input>` can be

A game root, `game/`, any folder inside a game, `Game.exe` / `Game.sh`, `Game.app`,
`.apk` / `.aab`, a distribution `.zip` / `.tar.*`, a web build folder (or its
`game.zip`), a single `.rpa`, a single `.rpyc`. From packed distributions only the game's
part is unpacked, into a temporary folder that is removed at exit (`TMPDIR` chooses where);
outputs are named after the file you gave (`MyVN-1.0.apk` → `MyVN-1.0-src`). For Android
games that use Play Asset Delivery, pass the asset-pack split APK that holds the game.

## Selectors

Shared by `convert`, `extract`, `ls`. They match **logical** paths — the way Ren'Py sees
them (`images/bg.png`, without `game/`).

| Option | Description |
|---|---|
| `--include GLOB` | repeatable: `images/**`, `**/*.ogg` |
| `--exclude GLOB` | repeatable; applied after `--include` |
| `--kind KIND` | repeatable: `image`, `audio`, `video`, `font`, `script`, `translation`, `python`, `data`, `other` |
| `--archive NAME` | only from the given archives: `images.rpa` or `images` |

---

## Commands

### inspect

```
rpa2src inspect <input> [--json]
```

Reads only headers and indexes plus a quick pass over the script ASTs (the Scan stage),
so it is fast even on games of tens of gigabytes. If the game uses its own loader or
encryption, the `Protection` line names the place in the code and suggests `--inject`.
For Ren'Py older than 6.18 it shows the version and reports that it is not supported
(`VER010`).

```
$ rpa2src inspect ~/Games/MyVN-1.2-pc
MyVN 1.2                              ~/Games/MyVN-1.2-pc
  Platform      pc (windows, linux)
  Ren'Py        7.4.11 · python 2.7   confidence: high
                  renpy/vc_version.py → 7.4.11.2266
                  lib/py2-windows-x86_64
  Archives      archive.rpa   RPA-3.0   1.92 GiB   3 904 files
                images.rpa    RPA-3.0    402 MiB     842 files
                scripts.rpa   RPA-3.0    4.1 MiB      61 files
  Loose files   12
  Scripts       58 .rpyc (RPC2) · 3 .rpy (2 match, 1 stale)
  Translations  russian, spanish
  Protection    none detected
  Shadowed      4 files (loose overrides archive)
```

```json
{
  "schema": "rpa2src.inspect/1",
  "root": "/home/u/Games/MyVN-1.2-pc",
  "title": "MyVN 1.2",
  "platform": "pc",
  "renpy": {
    "version": "7.4.11", "python": 2, "confidence": "high",
    "evidence": [
      {"source": "renpy/vc_version.py", "value": "7.4.11.2266"},
      {"source": "lib/", "value": "py2-windows-x86_64"}
    ]
  },
  "archives": [
    {"path": "game/archive.rpa", "format": "RPA-3.0", "size": 2061584302, "entries": 3904}
  ],
  "scripts": {"rpyc": 58, "rpy": 3, "rpy_matching": 2, "rpy_stale": 1},
  "translations": ["russian", "spanish"],
  "protections": [],
  "shadowed": 4
}
```

### convert

```
rpa2src convert <input> [-o DIR] [options] [selectors]
```

| Option | Default | Description |
|---|---|---|
| `-o, --output DIR` | `<input>-src` next to the input | project directory; cannot be inside the input |
| `--if-exists {fail,resume,overwrite}` | `fail` | what to do if the directory already exists ([§Policy](#--if-exists-policy)) |
| `--resume` | | same as `--if-exists resume` |
| `--scripts {decompile,keep-rpyc,skip}` | `decompile` | `keep-rpyc` — just carry the `.rpyc` over |
| `--assets {extract,skip}` | `extract` | `skip` — scripts only (e.g. for translation) |
| `--prefer-source {auto,always,never}` | `auto` | use an original `.rpy` instead of decompiling; `auto` — if its MD5 matches the `.rpyc` |
| `--names {auto,old-game,inplace,off}` | `auto` | where to put the original `.rpyc` files so statement names and saves stay compatible (kind `names` in the manifest) |
| `--keep-shadowed` | | keep shadowed copies in `.rpa2src/shadowed/` |
| `--script-version {keep,drop}` | `keep` | `script_version.txt` turns on the engine's compatibility mode |
| `--renpy-version VER` | auto | override the detected version and profile |
| `--try-harder` | | anti-obfuscation heuristics (slower) |
| `--inject` | | first launch the game once and capture a dump (like `inject`; the dump goes to `.rpa2src/dump/`, which `.gitignore` excludes). Asks for confirmation; not combinable with `--dump`; `--dry-run` never launches |
| `--inject-what`, `--inject-include`, `--inject-timeout`, `--inject-show-window` | | `inject`'s `--what`, `--include`, `--timeout`, `--show-window` |
| `--yes` | | don't ask before launching the game |
| `--dump DIR` | `<input>-dump`, if present | use an existing dump |
| `--no-dump` | | don't use a dump even if one is found next to the game |
| `--dump-mode {fill,override}` | `fill` | `fill` — the dump replaces only scripts that couldn't be read offline and files whose bytes look encrypted, and adds files offline didn't see; `override` — everything in the dump wins |
| `--init-offset {auto,on,off}` | `auto` | see `decompile` |
| `--sl-displayable NAME=SPEC` | | see `decompile`; repeatable |
| `--line-layout {preserve,compact}` | `preserve` | see `decompile` |
| `--pyc {decompile,keep}` | `decompile` | Python modules the game ships only as `.pyc`: decompile them and keep the source of each one that compiles back to the same bytecode ([below](#python-bytecode)); `keep` — leave them as bytecode |
| `--pyc-decompiler CMD` | | an extra decompiler, tried before the built-in ones (uncompyle6, depyo): a program that prints the source of the `.pyc` it is given; `{}` stands for the file, otherwise it is appended (e.g. `pycdc`) |
| `--pyc-python PATH` | auto | the Python that checks the decompiled source: an interpreter, or a Ren'Py SDK folder. Default: the cached SDK of the game's version, then any SDK in the cache, then `pythonX.Y` on `PATH` |
| `--report {md,json,none}` | `md` | report in `.rpa2src/`: `report.md`, or `report.json` (schema `rpa2src.report/1`) |
| `--git` | | `git init` and an initial commit |
| `--dry-run` | | print the plan and exit |
| `--strict` | | warnings → exit code 3 |
| `--reproducible` | | no generation time and no absolute paths in the manifest |

```
$ rpa2src convert ~/Games/MyVN-1.2-pc
rpa2src 0.1.0 · MyVN 1.2 · Ren'Py 7.4.11 (py2, high confidence) · pc
Output: ~/Games/MyVN-1.2-pc-src

  ✓ Index       3 archives · 4 819 entries · 2.31 GiB                   0.4s
  ✓ Scan        58 scripts · 2 custom displayables · no custom loaders  0.9s
  ✓ Plan        4 754 assets · 58 scripts · 14 skipped · 4 shadowed
  ✓ Assets      4 754/4 754 · 2.31 GiB · 412 MiB/s                      5.8s
  ! Decompile   57/58 · 1 fallback                                      9.1s
  ✓ Assemble    old-game/ (58) · .gitignore · report                    0.2s

Done in 16.4s with 1 warning.
  DEC031 game/screens.rpy:212  unknown screen displayable 'my_bar' → kept screens.rpyc
         hint: rerun with --sl-displayable my_bar=my_bar-0

Next:   open ~/Games/MyVN-1.2-pc-src in Ren'Py SDK 7.4.11
Report: ~/Games/MyVN-1.2-pc-src/.rpa2src/report.md
```

While the command runs, the stage lines are live progress bars; when it finishes they are
replaced by summary lines.

#### Python bytecode

Some games ship their own Python modules only as `.pyc` (Summertime Saga does). Convert
decompiles them, then has the Python the bytecode was compiled for compile the result
(it never runs it) and compares the code objects, ignoring line numbers and file names:

- `identical` — the same bytecode;
- `equivalent` — the same once unreachable instructions, `NOP`s and `EXTENDED_ARG`s are
  dropped and jumps are compared by where they lead (decompilers write `else:` after a
  `return`, and drop `pass`). Names, constants and every reachable instruction match
  (except the line number a Python 3.13+ class body keeps in `__firstlineno__`).

Only those modules become `.py` files (`decompiled-python` in the manifest, with the
verdict and the decompiler). The rest stay `.pyc`, imported by `game/!rpa2src_bytecode.rpy`
(PRJ020), with the best attempt in `.rpa2src/pyc/` and the reason in the manifest.

The decompilers come with `pip install "rpa2src[pyc]"` (not in the standalone binaries):
[uncompyle6](https://github.com/rocky/python-uncompyle6) for Python 2.7 and
[depyo](https://github.com/skuznetsov/depyo.py) for Python 3 (and for 2.7 what uncompyle6
cannot do). Each module goes to one
decompiler after another until one produces source that checks out:
plugins (`add_pyc_decompiler`, [API.md](API.md)) and `--pyc-decompiler` first, then
uncompyle6, then depyo, then batch plugins (`add_pyc_batch_decompiler`) on what is left.
Both built-in ones run in a separate process per module, which writes nothing but the
source.

| Ren'Py | Python | Verified in our tests |
|---|---|---|
| 6.18–7.x | 2.7 | 58 of 120 Ren'Py 7.4 engine modules (uncompyle6, then depyo) |
| 8.0–8.3 | 3.9 | 14 of 156 Ren'Py 8.3 engine modules (depyo) |
| 8.4+ | 3.12 | 210 of 498 Summertime Saga modules (depyo); 249 with a patched pycdc as `--pyc-decompiler`; 429 with PyLingual on top |

For what is left, [PyLingual](https://github.com/syssec-utd/pylingual) (Python 3.6–3.13,
GPLv3) does best by far, but it is heavy: PyTorch, about 2.5 GB of models from Hugging
Face, ~25 s to load them and ~10 s a module on a CPU. rpa2src ships a plugin for it that
runs it once, after the other decompilers, on the modules they did not get right:

```sh
uv tool install git+https://github.com/syssec-utd/pylingual   # Python 3.12+
rpa2src --plugin rpa2src.contrib.pylingual convert ~/Games/SomeVN-pc
```

`RPA2SRC_PYLINGUAL` names its command when `pylingual` is not on PATH, and
`RPA2SRC_PYLINGUAL_TIMEOUT` sets the seconds allowed per module (default 300). The models
are fetched on first use; `HF_HUB_OFFLINE=1` keeps it offline after that. PyLingual runs
as a program of its own, so the plugin works from the standalone binaries too.

The checking interpreter is the one in the game's Ren'Py SDK: `rpa2src verify --download`
caches it.

### extract

```
rpa2src extract <input | archive.rpa> [-o DIR] [--layout {merged,per-archive}]
                [--if-exists ...] [selectors]
```

- `merged` (default) — as the game sees it: one copy of each file under the overlay rules.
- `per-archive` — each archive into its own folder `<archive name>/…`, including shadowed
  copies; archives that share a name keep their folder too (`chapter1/images.rpa/…`).
- Default output is `<input>-extracted`. Everything is extracted, `.rpyc` included; use
  selectors to narrow it down.

### decompile

```
rpa2src decompile <file.rpyc | dir | input>... [-o DIR] [--if-exists ...]
                  [--try-harder] [--init-offset {auto,on,off}] [--renpy-version X.Y.Z]
                  [--sl-displayable NAME=SPEC]... [--translate LANG]
                  [--line-layout {preserve,compact}] [--stdout]
```

- Without `-o`, each `.rpy` is written next to its `.rpyc` (like unrpyc). If a whole game
  is given, scripts are read straight from the archives and `-o` is required.
- `--stdout` — for a single file: write to stdout.
- `--init-offset`: `auto` reconstructs `init offset` heuristically, unless the target
  engine predates the statement (6.99.10); `on` always; `off` writes an explicit priority
  on every `init` (equivalent code, just noisier).
- `--renpy-version X.Y.Z`: the engine the output is for. Detected from a game input; for
  loose `.rpyc` files the default is a current engine. `convert` uses the game's version.
- `SPEC` for `--sl-displayable`: `NAME=DISPLAYABLE[-CHILDREN]`, where `CHILDREN` is `0`,
  `1` or `many` (default `many`); compatible with unrpyc's format. Usually unnecessary:
  the Scan stage finds `renpy.register_sl_displayable` calls by itself.
- `--line-layout preserve` places statements on their original line numbers; `compact`
  drops the padding blank lines.
- `--translate LANG` substitutes dialogue with the translation from `tl/LANG` — for
  reading, not for building a project.

### ls

```
rpa2src ls <input | archive.rpa> [-l] [--tree] [--shadowed] [--sort {name,size,origin}] [selectors]
```

```
$ rpa2src ls ~/Games/MyVN-1.2-pc -l --include 'gui/textbox*'
     SIZE  ORIGIN               PATH
   48 213  dir:game             gui/textbox.png
   47 990  rpa:archive.rpa      gui/textbox.png          shadowed by dir:game
    9 120  rpa:archive.rpa      gui/textbox_small.png
```

### cat

```
rpa2src cat <input> <logical-path> [--decompile]
```

```
rpa2src cat MyVN-1.2-pc gui/textbox.png > textbox.png
rpa2src cat MyVN-1.2-pc screens.rpyc --decompile | less
```

### ast

```
rpa2src ast <file.rpyc> [--format {tree,json}] [--slot {1,2}] [--no-pyexpr] [--comparable]
```

`--comparable` drops line numbers and names so that output from different compilations
can be compared with `diff`.

### inject

```
rpa2src inject <input> [-o DIR] [--what {auto,scripts,all}] [--include NAME]...
               [--timeout SEC] [--show-window] [--no-launch] [--yes]
               [--if-exists {fail,overwrite}]
rpa2src inject <input> --remove
```

Puts a readable injector into `game/`, launches the game, waits until it hands over its
own scripts and files, closes it and cleans up. The result is a dump folder that
`convert` picks up automatically. How it works:
[DESIGN.md §5.10](DESIGN.md#510-inject--injection-mode).

| Option | Default | Description |
|---|---|---|
| `-o, --output DIR` | `<input>-dump` next to the input | where to write the dump |
| `--what {auto,scripts,all}` | `auto` | `auto` — scripts + files that couldn't be read offline or look encrypted; `scripts` — scripts only; `all` — everything the game sees (may take as much space as the game itself) |
| `--include NAME` | | add a file (its name inside `game/`) to the capture list (repeatable) |
| `--timeout SEC` | `300` | how long to wait for the dump; then the game is closed, exit code 5 |
| `--show-window` | | let the game open its window and play sound (default: headless, SDL dummy drivers) |
| `--if-exists {fail,overwrite}` | `fail` | what to do if the dump folder exists |
| `--no-launch` | | only install the injector; the user launches the game (Steam, Wine, a custom launcher) while rpa2src waits and shows progress |
| `--yes` | | don't ask for confirmation before launching |
| `--remove` | | remove a leftover injector (`zzz_rpa2src_inject.rpy` and the `.rpyc` the game compiled from it), e.g. after a power cut |

Works on unpacked PC (Windows, Linux) and macOS games; not on APKs, web builds or
archives (`INJ004`). If the game folder isn't writable, it fails with a hint to copy the
game elsewhere.

The launch is kept away from the player's data: `HOME`/`APPDATA` point to a temporary
folder inside the dump (so no persistent data or saves are touched), Steam is disabled, and
whatever the engine writes into the game folder (`log.txt`, `traceback.txt`, `errors.txt`,
new `game/cache/` and `game/saves/`) is restored or removed afterwards. The game's console
output is kept in the dump's `.rpa2src/game-output.txt`. In `--json` mode the payload's
progress arrives as `inject.stage`, `inject.item`, `inject.error` and `inject.done` events.

```
$ rpa2src inject ~/Games/ProtectedVN-pc
ProtectedVN · Ren'Py 8.2.1 (py3) · pc
Offline pass: 41 scripts unreadable (RPYC031: custom loads in game/protect.rpy:12)
              1 208 files look encrypted (signature mismatch)

This will RUN THE GAME so it can decrypt its own files.
  injector  ~/Games/ProtectedVN-pc/game/zzz_rpa2src_inject.rpy  (plain text, read it if you like)
  dump      ~/Games/ProtectedVN-pc-dump
Continue? [y/N] y

  ✓ Launch      ProtectedVN.sh (pid 41233)                1.8s
  ✓ Scripts     41/41                                     0.7s
  ✓ Files       1 208/1 208 · 512 MiB                     6.2s
  ✓ Cleanup     game closed · injector removed

Dump ready: ~/Games/ProtectedVN-pc-dump
Next: rpa2src convert ~/Games/ProtectedVN-pc    (the dump is picked up automatically)
```

The same in one command: `rpa2src convert ~/Games/ProtectedVN-pc --inject`.

### verify

```
rpa2src verify <project> [--against <input>]
               [--sdk PATH | --sdk-version VER] [--download]
               [--keep-temp] [--timeout SECONDS] [--yes] [--json]
```

Recompiles the project with a Ren'Py SDK in a temporary copy and compares every
decompiled script's AST with the original compiled script.

- The SDK: `--sdk PATH` (an unpacked SDK), or `--sdk-version X.Y.Z` looked up in the
  cache (`$RPA2SRC_CACHE_DIR/sdk/renpy-X.Y.Z-sdk`). Without either, the game's version from
  the project manifest is used. `--download` fetches a missing SDK from renpy.org.
- The originals: `--against INPUT`, else the input recorded in the manifest, else the
  compiled scripts the project keeps in `old-game/` (or next to the sources with
  `--names inplace`). So a project can be verified without the original game.
- Before running, a warning is shown: compiling with the SDK executes the game's `init`
  code. `--yes` confirms without asking (for CI); without a terminal and without `--yes`
  the command refuses (`IN040`).
- Per file: `identical` (same AST, line numbers included), `equivalent` (same AST once
  line numbers and layout are ignored: `PyCode.hashcode` hashes a python block with the
  indentation it had in the file), `differs` (with the path to the first difference),
  `failed` (no compiled script produced, or it cannot be loaded) or `skipped` (no
  original found).
- Exit code `4` if anything `differs` or `failed`; a compile error is exit code `1` and
  shows the SDK's own error message.

```
$ rpa2src verify ~/Games/MyVN-1.2-pc-src --download
Compiling with Ren'Py SDK 7.4.11 (~/.cache/rpa2src/sdk/renpy-7.4.11-sdk) …
  identical      54
  equivalent      3   (line numbers or layout differ)
  differs         1
    game/chapters/ch3.rpy: stmts[118].items[2].condition
        original:   'points > 3'
        recompiled: 'points >= 3'
Verdict: 57/58 match.
```

With `--json`: a single document with `"schema": "rpa2src.verify/1"`, the SDK, a
`summary` with the counts and one entry per file.

### plugins

```
rpa2src plugins [--json]
```

Shows plugins, their extension points and where they were loaded from (entry point or
`--plugin`). Installed plugins (packages with an entry point in the `rpa2src.plugins`
group) load for every command; `--no-plugins` turns them off, `--plugin FILE` adds one
from a file and `--plugin package.module` one from an importable module. A plugin that is given with `--plugin` and fails to load is an error
(PLG001); an installed one that fails is skipped with a warning (PLG002).

```
rpa2src --plugin mygame.py convert ~/Games/MyVN-1.0-pc
rpa2src --plugin mygame.py plugins
```

How to write one: [DESIGN §5.12](DESIGN.md#512-plugins) and the `rpa2src.plugins` module.

---

## Exit codes

| Code | Meaning |
|---|---|
| `0` | success (warnings possible) |
| `1` | error: input not recognized, no permission, fatal failure |
| `2` | invalid arguments |
| `3` | partial success: the project was assembled but has `fallback`/`failed` items; or warnings under `--strict` |
| `4` | `verify`: differences found (or a script could not be recompiled) |
| `5` | `inject`, `convert --inject`: the game produced no dump (`INJ010` crashed, `INJ011` timed out, `INJ012` the injector failed); the game's `traceback.txt` is shown |
| `130` | interrupted (Ctrl+C); the manifest is saved, continue with `--resume` |

## Output streams and JSON

- stdout carries data, stderr carries human-facing messages and progress.
- `inspect`, `ls`, `plugins`, `verify` with `--json` print **a single JSON document** with
  a `"schema"` field.
- `convert`, `extract`, `decompile`, `inject` with `--json` print **NDJSON events**, one
  per line:

```
{"v":1,"type":"stage","stage":"inject","state":"start","pid":41233}
{"v":1,"type":"stage","stage":"assets","state":"start","total":4754}
{"v":1,"type":"progress","stage":"assets","done":2901,"total":4754,"bytes":1503238553,"bytes_total":2480000000}
{"v":1,"type":"item","stage":"decompile","path":"game/chapters/ch1.rpy","status":"written"}
{"v":1,"type":"diag","code":"DEC031","level":"warning","path":"game/screens.rpy","line":212,"message":"unknown screen displayable 'my_bar'","hint":"--sl-displayable my_bar=my_bar-0"}
{"v":1,"type":"summary","status":"partial","exit_code":3,"written":4811,"fallback":1,"failed":0,"skipped":14,"output":"/home/u/Games/MyVN-1.2-pc-src"}
```

With `--dry-run`, `convert` emits a single `plan` event (`jobs`, `skipped`) instead of
doing the work.

The set of event types is stable within a `"v"`; new fields may be added without bumping
it. GUI wrappers can be built on top of this stream.

## `--if-exists` policy

| Value | Behaviour |
|---|---|
| `fail` (default) | if the directory exists and is not empty — error with a hint |
| `resume` | only if it contains a manifest from the same input and the same major rpa2src version; finishes what's missing |
| `overwrite` | deletes **only the files listed in the previous manifest** and rebuilds; leaves other files alone, and errors if they get in the way |

## Config

TOML. Sections are commands, `[global]` holds shared options; keys are long option names
with `_` instead of `-`.

```toml
[global]
jobs = 6

[convert]
names = "old-game"
git = true
report = "json"

[decompile]
init_offset = "auto"
sl_displayable = ["my_bar=my_bar-0", "hud=hud-many"]
```

Precedence: CLI arguments > environment variables > config > defaults. The config cannot
execute code, load plugins or name programs to run (`pyc_decompiler`, `pyc_python`).

## Environment variables

| Variable | Meaning |
|---|---|
| `RPA2SRC_CONFIG` | path to the config |
| `RPA2SRC_JOBS` | same as `--jobs` |
| `RPA2SRC_NO_PLUGINS` | same as `--no-plugins` |
| `RPA2SRC_CACHE_DIR` | SDK cache for `verify` (default: the platform cache dir) |
| `RPA2SRC_PYLINGUAL` | command for the PyLingual plugin (default: `pylingual` on PATH) |
| `RPA2SRC_PYLINGUAL_TIMEOUT` | seconds PyLingual may spend on one module (default 300) |
| `NO_COLOR` | disable color |

## Drag and drop onto `rpa2src.exe` (Windows)

- `rpa2src.exe <path>` = `convert <path>` with defaults.
- If the process owns its console (not started from a terminal), it ends with
  "Press Enter to close", on both success and failure, so the window never vanishes
  silently.
- If `<path>-src` already exists and is our project from the same input, the program asks
  `[R]esume / [O]verwrite / [C]ancel`. In non-interactive mode it errors with a hint.

## Recipes

```sh
# See what's inside without unpacking anything
rpa2src inspect ~/Games/MyVN-1.2-pc

# Full project with git — a base for a mod
rpa2src convert ~/Games/MyVN-1.2-pc -o ~/dev/myvn --git

# Scripts only, without gigabytes of assets (e.g. for translation)
rpa2src convert ~/Games/MyVN-1.2-pc --assets skip

# Music only
rpa2src extract ~/Games/MyVN-1.2-pc --kind audio -o music

# Which archive holds a file, and is it shadowed
rpa2src ls ~/Games/MyVN-1.2-pc -l --include 'gui/textbox*'

# Look at a single screen
rpa2src cat ~/Games/MyVN-1.2-pc screens.rpyc --decompile | less

# Check decompilation accuracy
rpa2src verify ~/dev/myvn --sdk-version 7.4.11 --download

# A game with its own encryption: capture a dump by running the game, then build the project
rpa2src convert ~/Games/ProtectedVN-pc --inject

# The same, but I launch the game myself (e.g. through Steam); rpa2src waits for the dump
rpa2src inject ~/Games/ProtectedVN-pc --no-launch
rpa2src convert ~/Games/ProtectedVN-pc
```
