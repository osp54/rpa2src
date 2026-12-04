# Diagnostics reference

Every problem rpa2src reports carries a stable code. The prefix names the subsystem; the
level (`info`, `warning`, `error`) is given per code below. Codes appear in the terminal,
in `--json` event streams (`"type": "diag"`) and in `.rpa2src/manifest.json`.

Codes are never reused for a different meaning. Gaps in the numbering are reserved. From
1.0 the codes and their levels are frozen: a new problem gets a new code, and
`tests/unit/test_diagnostic_codes.py` checks that this page and the code agree.

| Prefix | Subsystem |
|---|---|
| `IN` | input and output paths, command-line arguments |
| `VER` | Ren'Py version detection |
| `ARC` | RPA archives and runtime loaders |
| `VFS` | the virtual file system (lookup, shadowing, path safety) |
| `RPYC` | the compiled-script container and its pickle |
| `DEC` | the decompiler |
| `PRJ` | project assembly |
| `PYC` | Python modules shipped as bytecode (decompiling and checking them) |
| `INJ` | injection mode |
| `PLG` | plugins |
| `SEC` | security: refused pickle content |

## IN — input and output

| Code | Level | Meaning |
|---|---|---|
| IN000 | error | the input path does not exist |
| IN001 | error | the input is not a Ren'Py game, archive or compiled script |
| IN002 | error | `convert`/`extract` got a single `.rpyc`; use `decompile` |
| IN003 | error | `convert` needs a game folder, not standalone archives or scripts |
| IN010 | error | the zip/apk/tar cannot be read |
| IN011 | error | not enough temporary space to unpack the game from a zip/apk/tar (`TMPDIR` chooses where) |
| IN012 | error | the zip is password-protected |
| IN020 | error | the output directory is inside the input |
| IN021 | error | the output path exists and is not a directory |
| IN022 | error | the output directory exists and is not empty (see `--if-exists`) |
| IN023 | error | the output directory was not created by this rpa2src command; refusing to overwrite or resume it |
| IN024 | error | `--resume` into an output produced from a different input |
| IN025 | error | the `--log-file` cannot be opened |
| IN030 | error | malformed `--sl-displayable` value |
| IN031 | error | decompiling a whole game needs `-o` |
| IN032 | error | `--stdout` needs exactly one script |
| IN033 | error | `cat --decompile` needs a compiled script (`.rpyc`, `.rpymc`) |
| IN040 | error | `verify`, `inject` and `convert --inject` run game code and need confirmation (`--yes`), or the confirmation was declined |
| IN041 | error | malformed Ren'Py version (expected `X.Y.Z`) |
| IN042 | error | `--inject` and `--dump` cannot be combined |
| IN050 | error | not a project made by `rpa2src convert` (no manifest) |
| IN051 | error | `verify` cannot find the original game; pass `--against` |
| IN060 | error | the config file (`--config`, `RPA2SRC_CONFIG`) is missing or not valid TOML |
| IN061 | error | the config has an unknown section or option, a value of the wrong type, or an option that is not allowed there (`plugin`, `yes`) |

## VER — version detection

| Code | Level | Meaning |
|---|---|---|
| VER002 | warning | the Ren'Py version could not be determined reliably; pass `--renpy-version` |
| VER010 | error | the game was made with Ren'Py older than 6.18, which is not supported |
| VER020 | error | `--sdk` does not point to a Ren'Py SDK |
| VER021 | error | the SDK could not be downloaded |
| VER022 | error | the SDK download is unexpectedly large |
| VER023 | error | the SDK archive has an unexpected layout or unsafe members |
| VER024 | error | no Windows Python found in the SDK |
| VER025 | warning | the SDK version differs from the game's Ren'Py version |
| VER026 | error | the SDK is not cached and `--download` was not given, or the version is unknown |
| VER027 | error | `verify`: the project has no decompiled scripts |
| VER030 | error | the SDK could not be started |
| VER031 | error | the SDK compile timed out (`--timeout`) |
| VER032 | error | the SDK could not compile the project; its error message follows |

## ARC — archives and loaders

| Code | Level | Meaning |
|---|---|---|
| ARC000 | error | an archive could not be read (I/O error) |
| ARC001 | error | not a known RPA header |
| ARC002 | error | malformed RPA header, or the index offset is outside the file |
| ARC003 | error | the archive index is not a valid pickle of the expected shape |
| ARC004 | error | an index entry points outside the archive |
| ARC010 | error | a `.rpa` with an unknown header that could not be read: probably a custom format; try `--try-harder` or `--inject` |
| ARC011 | info | an unofficial `RPA-*` variant was read; the message says where the index and the key were found |
| ARC012 | info | `--try-harder`: an archive with an unknown header was read heuristically (validated) |
| ARC013 | info | an archive with an unknown header was read by a plugin |
| ARC020 | warning | a member name is not UTF-8 and was decoded as latin-1 |
| ARC030 | error | a member could not be extracted |
| ARC040 | warning/info | the game installs a custom loader; files it decrypts at runtime may be unreadable offline (info when a dump is used) |
| ARC041 | warning | files whose bytes are no known format of the kind their extension names (encrypted?) were copied as they are; per file in the manifest, aggregated in the summary. The engine decodes media by content, so a WebP named `.png` is fine |
| ARC042 | info | files whose bytes did not match their extension were decoded by a plugin (`decoded_by` in the manifest) |

## VFS — file system

| Code | Level | Meaning |
|---|---|---|
| VFS001 | error | the requested file is not in the game |
| VFS003 | warning | an unsafe or colliding path was renamed in the output |
| VFS020 | info | `config.force_archives` is set: archives take precedence over loose files |

## RPYC — compiled-script container

| Code | Level | Meaning |
|---|---|---|
| RPYC001 | error | truncated slot table |
| RPYC002 | error | a slot points outside the file |
| RPYC010 | error | not a compiled Ren'Py script: the header is unknown and the data is not zlib (obfuscated? try `--inject`) |
| RPYC011 | error | a slot's data is not zlib (obfuscated? try `--inject`) |
| RPYC020 | info/error | slot 1 is missing (slot 2 used instead), or no usable slot |
| RPYC021 | info | legacy RPYC v1 container (whole-file zlib) |
| RPYC022 | info | Python 2 pickle (Ren'Py 7 or older) |
| RPYC023 | warning | byte strings that are not UTF-8 were decoded as latin-1 |
| RPYC024 | info | a game-defined class was loaded as an inert stub (normal for custom statements and displayables) |
| RPYC030 | error | pickle nesting too deep |
| RPYC031 | error | the pickle does not fit the class it references |
| RPYC032 | error | the pickle is not a `(data, statements)` pair |
| RPYC040 | error | the file is obfuscated and no `--try-harder` strategy could read it |
| RPYC041 | info | the file is obfuscated and was read with `--try-harder` |
| RPYC042 | info | the file did not load as a standard `.rpyc` and was decrypted by a plugin |

## DEC — decompiler

| Code | Level | Meaning |
|---|---|---|
| DEC000 | error | nothing was decompiled |
| DEC001 | error | decompiling a file failed (the message carries the cause); `convert` keeps the `.rpyc` |
| DEC002 | error | statement nesting too deep |
| DEC005 | warning | two scripts claim the same output path; the second gets a suffix |
| DEC010 | error/warning | the decompiler met a construct it cannot write (warning with `--permissive`) |
| DEC011 | error | a required init, init label or translate block is missing |
| DEC012 | error | mismatched paired statements |
| DEC013 | error | unknown `rpy` directive |
| DEC020 | info | decompiler note |
| DEC030 | error | a screen language 1 screen has code the SL1 decompiler does not understand (an unexpected Python AST node or block layout) |
| DEC031 | error | unknown custom screen displayable; pass `--sl-displayable` |
| DEC032 | info | a statement name for a custom displayable was guessed |
| DEC033 | error | a block cannot start on the same line as an `at transform` block |
| DEC034 | error | the Ren'Py 8.5+ test language is not supported yet |
| DEC040 | error | canonical code for a translation block could not be computed |
| DEC041 | warning | `--translate`: no translations for that language in this file |

## PRJ — project assembly

| Code | Level | Meaning |
|---|---|---|
| PRJ005 | warning | two files map to the same output path (extract); the second is skipped |
| PRJ010 | info | a shipped `.rpy` does not match its `.rpyc`; the decompiled version is used and the shipped one kept in `.rpa2src/stale-sources/` |
| PRJ020 | warning | the game's own Python modules ship only as bytecode (`.pyc`/`.pyo`), which a stock engine does not import (the build carries a modified one); `game/!rpa2src_bytecode.rpy` is added to import them. The bytecode only loads on the Python of the game's Ren'Py version. Raised for what is left once `--pyc decompile` has run (PYC001) |

## PYC — Python bytecode

Modules a game ships only as `.pyc` are decompiled (`--pyc decompile`, the default), and a
module's source is used only when the Python it was compiled for turns it back into the
same bytecode. See `--pyc` in [CLI.md](CLI.md).

| Code | Level | Meaning |
|---|---|---|
| PYC001 | info | modules decompiled and checked, with how many are `identical` and `equivalent`, the decompilers and the Python that checked them. They are written as `.py` in place of the `.pyc` |
| PYC010 | warning | modules no decompiler turned into source that compiles back to the same bytecode; they stay `.pyc`. The best attempt is in `.rpa2src/pyc/`, the reason in the manifest entry's `pyc` field |
| PYC020 | info | no decompiler supports this Python version: the optional ones (`rpa2src[pyc]`: uncompyle6, depyo) are not installed, or this is a standalone binary, and there is no `--pyc-decompiler`; the modules stay bytecode |
| PYC021 | info | no interpreter of the bytecode's Python version was found to check decompiled source with (none in the cached SDKs, none on `PATH`, no `--pyc-python`); the modules stay bytecode |
| PYC022 | warning | `.pyc` files whose magic number is not a Python version rpa2src knows; left as they are |

## INJ — injection mode

| Code | Level | Meaning |
|---|---|---|
| INJ001 | error | the game folder is not writable; copy the game and run on the copy |
| INJ002 | error | no way to launch this game on this system was found; use `--no-launch` |
| INJ003 | error | the game's Linux binary is not executable (unpacked without permissions) |
| INJ004 | error | injection needs an unpacked PC or Mac game, not an APK, web build or archive |
| INJ010 | error | the game exited without producing a dump; its `traceback.txt` or output follows (exit code 5) |
| INJ011 | error | no dump within `--timeout`; the game was closed (exit code 5) |
| INJ012 | error | the injector failed inside the game; its traceback follows (exit code 5) |
| INJ021 | warning | the game could not hand over one script or file; the payload's error follows |
| INJ030 | info | a dump is used: made by `--inject`, or found next to the game (`--no-dump` ignores it) |
| INJ031 | info | a script unreadable offline was replaced by the game's own copy from the dump |
| INJ032 | info | `--dry-run`: the game is not launched |
| INJ040 | error | `--dump` does not point to a finished dump (no `DONE` or `manifest.json`) |

## PLG — plugins

| Code | Level | Meaning |
|---|---|---|
| PLG001 | error | a `--plugin` file is missing, fails to import, has no `register(registry)` or fails in it |
| PLG002 | warning | an installed plugin (entry point) failed to load and was skipped |
| PLG010 | error | a plugin's archive strategy raised an exception on an archive |
| PLG020 | warning | a plugin's post-processor failed (the project is complete without it) |

## SEC — security

| Code | Level | Meaning |
|---|---|---|
| SEC001 | error | a pickle references a global outside the allowlist; nothing was executed |
| SEC002 | error | a pickle uses persistent ids |
| SEC010 | warning | `--permissive`: a forbidden global was replaced by an inert stub |
