"""Python modules a game ships only as bytecode (PRJ020).

Stock Ren'Py imports ``.py`` files from the game directory and its archives, never ``.pyc``.
A game whose own modules exist only as ``.pyc`` (Summertime Saga) runs because its build
carries a modified engine; the converted project would not start in a stock SDK. Convert
then adds :data:`SHIM`, a script that imports that bytecode, so the project runs in the SDK
of the game's Ren'Py version (bytecode only loads on the Python it was compiled for).
Convert first decompiles what it can (:mod:`rpa2src.pyc`); this covers the rest.
"""

from __future__ import annotations

from collections.abc import Iterable

#: under ``game/``; ``!`` sorts it before every other script, so its early block runs first
SHIM_PATH = "!rpa2src_bytecode.rpy"

SHIM = '''\
# Added by rpa2src. This game imports Python modules that it ships only as bytecode
# (.pyc, without the .py source). Stock Ren'Py imports only .py files from the game
# directory - the game's own build carries a modified engine - so this lets the project
# import them. Bytecode only loads on the Python it was compiled for: use the SDK of the
# game's Ren'Py version. Delete this file once the modules have their source.

python early hide:
    # self-contained: under Python 2, `hide` code runs with separate globals and
    # locals, so methods cannot see this block's names
    class Rpa2srcBytecodeImporter(object):
        prefixes = ("", "python-packages/")

        def __init__(self):
            try:
                from importlib.util import MAGIC_NUMBER
                self.magic, self.header, self.suffixes = MAGIC_NUMBER, 16, (".pyc",)
            except ImportError:  # Python 2
                import imp
                self.magic, self.header, self.suffixes = imp.get_magic(), 8, (".pyc", ".pyo")

        def _find(self, fullname):
            base = fullname.replace(".", "/")
            for prefix in self.prefixes:
                for suffix in self.suffixes:
                    for name, package in ((base + "/__init__", True), (base, False)):
                        fn = prefix + name + suffix
                        if renpy.loader.loadable(fn):
                            if renpy.loader.loadable(prefix + name + ".py"):
                                return None  # the engine imports the source itself
                            return fn, package
            return None

        def _code(self, fn):
            import marshal
            data = renpy.loader.load(fn).read()
            if data[:4] != self.magic:
                raise ImportError(fn + " was compiled for another version of Python "
                                  "than this Ren'Py's")
            return marshal.loads(data[self.header:])

        def _setup(self, module, fullname, fn, package):
            # Ren'Py 6/7 compile scripts with unicode_literals (and 7.x's store rebinds
            # `str` to unicode), while Python 2 wants its native strings here
            native = type(object.__name__)
            module.__file__ = native(fn)
            module.__loader__ = self
            if package:
                module.__path__ = [native(fn.rpartition("/")[0])]
                module.__package__ = native(fullname)
            else:
                module.__package__ = native(fullname.rpartition(".")[0])

        # Python 3
        def find_spec(self, fullname, path=None, target=None):
            found = self._find(fullname)
            if found is None:
                return None
            import importlib.util
            return importlib.util.spec_from_loader(fullname, self, origin=found[0],
                                                   is_package=found[1])

        def create_module(self, spec):
            return None

        def exec_module(self, module):
            fn, package = self._find(module.__name__)
            self._setup(module, module.__name__, fn, package)
            exec(self._code(fn), module.__dict__)

        # Python 2
        def find_module(self, fullname, path=None):
            return self if self._find(fullname) else None

        def load_module(self, fullname):
            import imp
            import sys
            fn, package = self._find(fullname)
            module = sys.modules.get(fullname)
            if module is None:
                module = sys.modules[fullname] = imp.new_module(fullname)
            self._setup(module, fullname, fn, package)
            try:
                exec(self._code(fn), module.__dict__)
            except BaseException:
                del sys.modules[fullname]
                raise
            return module

    import sys
    sys.meta_path.insert(0, Rpa2srcBytecodeImporter())
'''


def bytecode_only(paths: Iterable[str]) -> list[str]:
    """Logical paths of ``.pyc``/``.pyo`` modules without a ``.py`` next to them.

    ``__pycache__`` is CPython's cache of a source file, not a sourceless module.
    """
    paths = list(paths)
    present = {p.lower() for p in paths}
    out = []
    for p in paths:
        low = p.lower()
        if not low.endswith((".pyc", ".pyo")) or "__pycache__/" in low:
            continue
        if low[:-1] not in present:
            out.append(p)
    return sorted(out)
