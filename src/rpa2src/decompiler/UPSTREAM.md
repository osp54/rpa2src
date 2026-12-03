# Upstream: unrpyc

The decompiler is a port of [unrpyc](https://github.com/CensoredUsername/unrpyc) (MIT).

- Branch: `master`
- Commit: `3ae8334ed71a05535927dcc559663d3aca51215b` (2026-02-23, "Install un.rpyc build
  requirements during testing.")
- Ported files keep the upstream copyright lines and MIT notice.

## File mapping

| unrpyc                              | rpa2src                                   |
|-------------------------------------|-------------------------------------------|
| `decompiler/magic.py`               | `formats/safepickle.py` (fake classes, safe unpickler; rewritten) |
| `decompiler/renpycompat.py`         | `formats/safepickle.py` (special classes) + `decompiler/renpycompat.py` (name refs) |
| `decompiler/util.py`                | `decompiler/util.py`                       |
| `decompiler/__init__.py`            | `decompiler/script.py`                     |
| `decompiler/atldecompiler.py`       | `decompiler/atl.py`                        |
| `decompiler/sl2decompiler.py`       | `decompiler/sl2.py`                        |
| `decompiler/testcasedecompiler.py`  | `decompiler/testcase.py`                   |
| `decompiler/translate.py`           | `decompiler/translate.py`                  |
| `decompiler/astdump.py`             | `decompiler/astdump.py`                    |
| `deobfuscate.py`                    | `decompiler/deobf.py`                      |
| `decompiler/screendecompiler.py` (`legacy`, `13f7e0e`) | `decompiler/sl1.py` (Python 2 AST converted to `ast`; `codegen.py` replaced by `ast.unparse`) |
| `unrpyc.py` (driver)                | `decompiler/__init__.py` (rewritten as a pure API) |

`decompiler/scan.py` and `decompiler/errors.py` are new. The SL1 decompiler no longer exists on
unrpyc's `master`; `decompiler/sl1.py` is ported from the `legacy` branch (commit
`13f7e0ec56a7134a5afc89d70f3e48823e715f3e`), with `screen 1` in the output.

## Local changes worth carrying back or re-checking on an upstream update

- Safe unpickling: allowlist only (fake `renpy.*` classes, stubbed `store.*`, a few builtins);
  everything else raises `UnsafePickleError` (SEC001), `persistent_load` is refused (SEC002).
  `NameRef` replaces the `sys.modules` fake package, so there is no global state.
- Class-level defaults for attributes Ren'Py 8.4+ omits from pickles (`With.expr`,
  `RawBlock.animation`, SL `variable`/`hotspot`/`index_expression`/`id`/`block`, ...).
- Errors are `DecompileError(FormatError)` with DEC codes instead of asserts/prints;
  log output goes to diagnostics; `permissive` turns unknown nodes/displayables into
  placeholders with warnings.
- `line_layout="compact"` (at most one blank line).
- Python blocks (`python:`, `init python`, SL `python:`, testcase `python:`): one
  helper (`python_block_lines`/`write_python_block`) handles the pre-8.4 storage
  (relative indentation) and 8.4+ `PyCode.dedent` (`col_offset`, continuation lines
  dedented too, margin-0 padding line). The original margin is reused so the stored
  hashcode matches.
- Ren'Py 8.5+ statement names (`name_serial`/`name_version`) in the comparable dump;
  Ren'Py 8.6 implicit trailing `return` placed after the last line is not printed.
- Say inside a menu advances to its own line (upstream put it one line early).
- SL `at transform:` is placed on the line before its ATL block (upstream used the
  block line, which moved the block one line down).
- SL `use` arguments that were spread over several lines go back on their lines
  (`reconstruct_arginfo(..., line, indent)`).
- User statement blocks keep their original relative indentation (column data).
- testcase: `if` with a test-node condition and `Block` bodies; Ren'Py 8.5+'s new test
  language raises DEC034 (not ported upstream either).
- `Translator.merge`, `collect_translations` (works on a deep copy: upstream's
  `translate_dialogue` rewrites nested blocks in place).
- `reconstruct_paraminfo`: trailing positional-only marker `/`.
- Comparable AST dump never mutates the AST and detects cycles.
