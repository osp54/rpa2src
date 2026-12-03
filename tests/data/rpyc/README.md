# .rpyc fixtures

Each directory holds `.rpyc` files compiled by a real Ren'Py SDK next to the `.rpy` sources
they were compiled from.

| Directory     | Compiled by                         | Contents |
|---------------|-------------------------------------|----------|
| `6.18.3/`     | Ren'Py 6.18.3 SDK (Python 2)        | own corpus, 6.18 dialect (see below) |
| `6.99.14.3/`  | Ren'Py 6.99.14.3 SDK (Python 2)     | own corpus without the say `id` clause |
| `7.4.11/`     | Ren'Py 7.4.11 SDK (Python 2)        | own corpus |
| `8.3.7/`      | Ren'Py 8.3.7 SDK                    | own corpus + `eight.rpy` |
| `8.6.2/`      | Ren'Py 8.6.2 SDK                    | own corpus + `eight.rpy`, no `testcases.rpy` |
| `8.2-unrpyc/` | Ren'Py 8.2 (by the unrpyc project)  | files from unrpyc's `testcases/` at commit 3ae8334, with unrpyc's verified `*.expected.rpy` output; Ren'Py sample code, MIT (see `LICENSE`) |

## Own corpus (written for rpa2src, MIT)

- `script.rpy`: characters, say variants (attributes, `id`, `with`), menu with caption and
  conditional choices, `call` with arguments / `from`, `call expression ... pass`,
  `jump expression`, labels with parameters, local labels, `define` / `default`,
  `image` (including ATL images), `transform` with parameters, `parallel`, `choice`,
  `block`/`repeat`, `on`, `time`, `function`, `show ... at/as/behind/zorder`, `scene`,
  `hide`, `with`, `if/elif/else`, `while`, `pause`, `window`, `nvl clear`, `$` and `python:`.
- `screens.rpy`: SL2 screens (parameters, `zorder`/`modal`/`tag`, `default`, `has`,
  `if/elif/else`, `for`, `$`/`python:`, `showif`, `key`, `timer`, `use` with arguments and
  `id`, `use` with a block + `transclude`, `viewport` with `has`), styles, and the custom
  statement `meter`.
- `00meter.rpy`: `python early` with `renpy.register_sl_displayable("meter", ...)`.
- `options.rpy`: `init offset`, `define config.*`, `config.file_open_callback` (custom
  loader hook seen by `scan`), `init 2:` with nested `define`, `python early`.
- `testcases.rpy` (7.4.11, 8.3.7 only): the pre-8.5 test language.
- `sl1.rpy` (6.18.3, 6.99.14.3 only): screen language 1 (`screen 1`): nested containers,
  `has`, `use` with and without arguments, `default`, `$` and `python:`, `if/elif/else`,
  `for`, `grid`, `side`, `viewport`, `key`, `imagemap` with `hotspot`, `tag`/`modal`/`zorder`.
  (7.4.11 fails to compile it: an engine bug with SL1 under `unicode_literals`.)
- `eight.rpy` (8.x only): f-strings with `=`, walrus, annotations, `define +=`, `define x[k]`,
  `camera:`, `show layer ... at transform:`, SL `at transform:` block.
- `tl/french/*.rpy`: generated with `renpy.sh <project> translate french`, with two strings
  translated; `tl/french/common.rpy` was dropped to keep the fixtures small.

6.18 dialect: Ren'Py 6.18 has no `init offset`, `default`, local labels, `transclude`,
`style_suffix`, `padding`, `register_sl_displayable` or test language, and `define
config.x` would create a store named `config`; `options.rpy`, `screens.rpy` and
`script.rpy` use the 6.18 equivalents (explicit `init` priorities, `init python`
assignments, a namespaced `define corpus.alt_name`), and `00meter.rpy` and
`testcases.rpy` are left out. 6.18 also predates the RPC2 container: its `.rpyc` files
are a single zlib stream (RPYC021).

## Rebuilding

Copy the `.rpy` files of a directory into `<project>/game/`, then with SDL dummy drivers:

    renpy.sh <project> translate french   # only to regenerate tl/
    renpy.sh <project> compile

`tests/decompile/test_decompile_roundtrip.py` (with `RPA2SRC_TEST_SDK`) recompiles the sources
itself for SDK versions that have no directory here.
