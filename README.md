# rpa2src

Turns a shipped Ren'Py game into a developer project: unpacks `.rpa` archives,
decompiles `.rpyc` into `.rpy` at their original paths, lays out assets exactly as the
engine sees them, and produces a folder you can open in the Ren'Py Launcher, run, edit
and build again.

```sh
rpa2src inspect ~/Games/MyVN-1.2-pc            # what's inside: Ren'Py version, archives, scripts, protections
rpa2src convert ~/Games/MyVN-1.2-pc            # → ~/Games/MyVN-1.2-pc-src (a project for the Ren'Py SDK)
rpa2src convert ~/Games/MyVN-1.2-pc --inject   # game with its own encryption: capture data by running the game
```

Supports games built with Ren'Py 6.18 and newer.

> **Status: feature-complete for 1.0, not yet released (0.1.0.dev0).** Working: `inspect`, `ls`, `cat`, `extract`,
> `decompile`, `ast`, `convert`, `verify` and injection mode (`inject`, `convert --inject`)
> for Ren'Py 6.18–8.6 games: PC and Mac folders, APK/AAB, web builds, zip and tar
> distributions; official and modified RPA archives; `--try-harder` for obfuscated scripts
> and unknown archive headers; screen language 1; plugins for game-specific formats
> (`--plugin`). Not supported: the Ren'Py 8.5+ test language (`testsuite`; such a file
> stays a `.rpyc` in the project, which still runs). Game modules shipped only as Python
> bytecode (`.pyc`) are decompiled where a decompiler manages it and the result is proven to
> compile back to the same bytecode; the rest stay `.pyc` and still load
> ([CLI.md](docs/CLI.md#python-bytecode)).
>

## Install

```sh
pipx install rpa2src        # or: uv tool install rpa2src / pip install rpa2src
```

No Python? Standalone binaries for Windows, macOS (Apple silicon and Intel) and Linux are
attached to each [GitHub release](https://github.com/osp54/rpa2src/releases). On Windows
you can drop a game folder onto `rpa2src.exe`.

```sh
rpa2src convert path/to/MyVN-1.0-pc        # → MyVN-1.0-pc-src/
rpa2src verify MyVN-1.0-pc-src --download  # recompile with the same SDK, compare ASTs
```

Games whose own Python modules ship only as `.pyc`: install the optional decompilers with
`pipx install "rpa2src[pyc]"` (uncompyle6 for Python 2.7, depyo for Python 3 and as a fallback);
for the modules they miss, the optional PyLingual plugin (`--plugin rpa2src.contrib.pylingual`,
[CLI.md](docs/CLI.md#python-bytecode)).

From a checkout: `pip install -e ".[dev]"`, then `pytest`.

## Documents

- [docs/DESIGN.md](docs/DESIGN.md) — goal, principles, language choice, architecture,
  security, testing, roadmap.
- [docs/CLI.md](docs/CLI.md) — command-line specification: commands, options, output,
  exit codes, JSON events, config.
- [docs/FORMATS.md](docs/FORMATS.md) — `.rpa` and `.rpyc` formats and the Ren'Py loader
  rules, checked against the engine source.
- [docs/API.md](docs/API.md) — the Python API, with a runnable example
- [docs/DIAGNOSTICS.md](docs/DIAGNOSTICS.md) — every diagnostic code and what it means
- [docs/RELEASING.md](docs/RELEASING.md) — how a release is made

## Key decisions

- **Python ≥ 3.11, no runtime dependencies** (the `.pyc` decompilers are an optional extra). The decompiler is ported from
  [unrpyc](https://github.com/CensoredUsername/unrpyc) (MIT) with attribution;
  distributed via PyPI and standalone binaries.
- **No `pickle.loads`** on game data — only a restricted unpickler with an allowlist.
- **The project always runs:** anything that fails to decompile stays as the original
  `.rpyc`.
- **Saves keep working:** the original `.rpyc` files go into `old-game/`, so Ren'Py keeps
  statement names stable when the project is rebuilt.
- **Accuracy is verifiable:** `rpa2src verify` compiles the project with the same SDK
  version and compares the AST with the original.
- **Games with their own encryption — injection mode:** rpa2src drops a small, readable
  `.rpy` into the game and launches it; the game hands over its decrypted scripts and
  files through its own loader. Decompilation still happens in the offline decompiler.
  The game is only launched on an explicit flag and after confirmation.

## What it's for

Translation and localization, mods, recovering your own lost sources, research and
preservation. Respect the licenses and rights of game authors.

## License

MIT — see [LICENSE](LICENSE).
