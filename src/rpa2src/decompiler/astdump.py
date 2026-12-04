# Copyright (c) 2013-2024 CensoredUsername, Jackmcbarn
# Copyright (c) 2026 rpa2src contributors
#
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in
# all copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.

# Ported code keeps upstream's structure to ease carrying fixes over.
# ruff: noqa: RUF012

"""Human-readable AST dump (port of unrpyc ``decompiler/astdump.py``).

Unlike upstream, ``comparable`` mode does not mutate the AST: normalized values are
computed on the fly. Circular references are detected by identity.
"""

from __future__ import annotations

import inspect
from io import StringIO

from .renpycompat import PYEXPR_TYPES, renpy

_MISSING = object()


def pformat(ast, comparable=False, no_pyexpr=False) -> str:
    out = StringIO()
    AstDumper(out, comparable=comparable, no_pyexpr=no_pyexpr).dump(ast)
    return out.getvalue()


def to_json(ast, comparable=False):
    """The tree as JSON-compatible data (``rpa2src ast --format json``)."""
    return _JsonBuilder(comparable).build(ast)


class _JsonBuilder:
    def __init__(self, comparable):
        self.dumper = AstDumper(None, comparable=comparable)
        self.active = set()

    def attrs(self, obj):
        out = {}
        for key in dir(obj):
            value = self.dumper.get_value(obj, key)
            if value is not _MISSING:
                out[key] = self.build(value)
        return out

    def build(self, obj):
        if obj is None or isinstance(obj, (bool, int, float)):
            return obj
        if isinstance(obj, complex):
            return {"_class": "complex", "value": repr(obj)}
        if isinstance(obj, PYEXPR_TYPES):
            return {"_class": AstDumper.class_name(type(obj)), "value": str(obj),
                    **self.attrs(obj)}
        if type(obj) is str:
            return obj
        if isinstance(obj, (bytes, bytearray)):
            return {"_class": "bytes", "value": bytes(obj).decode("latin-1")}
        if inspect.isclass(obj):
            return {"_class": "class", "name": AstDumper.class_name(obj)}
        key = id(obj)
        if key in self.active:
            return {"_ref": AstDumper.class_name(type(obj))}
        self.active.add(key)
        try:
            if isinstance(obj, (set, frozenset)):
                return sorted((self.build(v) for v in obj), key=repr)
            if isinstance(obj, (list, tuple)):
                return [self.build(v) for v in obj]
            if isinstance(obj, dict):
                return {str(k): self.build(v) for k, v in obj.items()}
            if isinstance(obj, str):
                return obj
            return {"_class": AstDumper.class_name(type(obj)), **self.attrs(obj)}
        finally:
            self.active.discard(key)


def _basename(path):
    if isinstance(path, bytes):
        return path.split(b'/')[-1].split(b'\\')[-1]
    return path.split('/')[-1].split('\\')[-1]


_PY2_STATEMENTS = frozenset({
    "FunctionDef", "ClassDef", "Return", "Delete", "Assign", "AugAssign", "Print", "For",
    "While", "If", "With", "Raise", "TryExcept", "TryFinally", "Assert", "Import",
    "ImportFrom", "Exec", "Global", "Expr", "Pass", "Break", "Continue",
})


class AstDumper:
    """
    An object which handles the walking of a tree of python objects
    it will create a human-readable representation of all interesting
    attributes and write this to a given stream
    """
    MAP_OPEN = {list: '[', tuple: '(', set: 'set({', frozenset: 'frozenset({'}
    MAP_CLOSE = {list: ']', tuple: ')', set: '})', frozenset: '})'}

    def __init__(self, out_file, no_pyexpr=False,
                 comparable=False, indentation="    "):
        self.indentation = indentation
        self.out_file = out_file
        self.comparable = comparable
        self.no_pyexpr = no_pyexpr

    def dump(self, ast):
        self.linenumber = 1
        self.indent = 0
        # We'll keep a stack of objects which we've traversed here so we don't recurse
        # endlessly on circular references
        self.passed = {}
        self.print_ast(ast)

    def print_ast(self, ast):
        # Decides which function should be used to print the given ast object.
        key = id(ast)
        if key in self.passed:
            self.p(f'<circular reference to object on line {self.passed[key]}>')
            return
        self.passed[key] = self.linenumber
        try:
            if isinstance(ast, (list, tuple, set, frozenset)):
                self.print_list(ast)
            elif isinstance(ast, PYEXPR_TYPES):
                self.print_pyexpr(ast)
            elif isinstance(ast, dict):
                self.print_dict(ast)
            elif isinstance(ast, str):
                self.print_string(ast)
            elif isinstance(ast, (bytes, bytearray)):
                self.print_bytes(ast)
            elif isinstance(ast, (int, bool, float, complex)) or ast is None:
                self.print_other(ast)
            elif inspect.isclass(ast):
                self.print_class(ast)
            else:
                self.print_object(ast)
        finally:
            del self.passed[key]

    def print_list(self, ast):
        # handles the printing of simple containers of N elements.
        if type(ast) not in (list, tuple, set, frozenset):
            self.p(self.class_name(type(ast)))

            for k in (list, tuple, set, frozenset):
                if isinstance(ast, k):
                    klass = k

        else:
            klass = ast.__class__

        items = list(ast)
        if klass in (set, frozenset):
            # deterministic output across processes (hash randomization)
            items.sort(key=repr)

        self.p(self.MAP_OPEN[klass])

        self.ind(1, items)
        for i, obj in enumerate(items):
            self.print_ast(obj)
            if i+1 != len(items):
                self.p(',')
                self.ind()
        self.ind(-1, items)
        self.p(self.MAP_CLOSE[klass])

    def print_dict(self, ast):
        # handles the printing of dictionaries
        if type(ast) is not dict:
            self.p(self.class_name(type(ast)))

        self.p('{')

        self.ind(1, ast)
        for i, key in enumerate(ast):
            self.print_ast(key)
            self.p(': ')
            self.print_ast(ast[key])
            if i+1 != len(ast):
                self.p(',')
                self.ind()
        self.ind(-1, ast)
        self.p('}')

    def get_value(self, ast, key):
        """Return the (normalized) value of attribute ``key``, or _MISSING to skip it."""
        if key.startswith('_'):
            return _MISSING
        try:
            value = getattr(ast, key)
        except Exception:
            return _MISSING
        if inspect.isroutine(value):
            return _MISSING
        if not self.comparable:
            return value

        if key == 'serial':
            return 0
        if key in ('name_serial', 'name_version'):
            # statement names: (file, version, serial) tuples before Ren'Py 8.5, separate
            # name_version / name_serial attributes since; omitted when at their defaults
            return _MISSING
        if key == 'col_offset':
            return 0  # TODO maybe make this match?
        if key == 'column':
            return 0  # a PyExpr's column depends on the layout of the source
        if (key == 'lineno' and type(ast).__module__ in ('_ast', 'ast')
                and type(ast).__name__ not in _PY2_STATEMENTS):
            # screen language 1 code is a Python 2 AST: statements keep their lines when
            # decompiled, a multi-line expression is printed on one line
            return 0
        if key == 'name' and type(value) is tuple and value:
            name = value[0]
            if isinstance(name, str):
                name = name.encode('utf-8')
            if isinstance(name, bytes):
                return (_basename(name), 0, 0)
            return value
        if key == 'location' and type(value) is tuple and value and isinstance(value[0], str):
            if len(value) == 4:
                return (_basename(value[0]), value[1], value[2], 0)
            if len(value) == 3:
                return (_basename(value[0]), value[1], 0)
            if len(value) == 2:
                return (_basename(value[0]), value[1])
            return value
        if key == 'loc' and type(value) is tuple and value and isinstance(value[0], str):
            return (_basename(value[0]), *value[1:])
        if key == 'filename' and isinstance(value, (str, bytes)):
            return _basename(value)
        if (key == 'parameters'
                and value is None
                and isinstance(ast, renpy.screenlang.ScreenLangScreen)):
            # When no parameters exist, some versions of Ren'Py set parameters
            # to None and some don't set it at all.
            return _MISSING
        if (key == 'hide'
                and value is False
                and isinstance(ast, (renpy.ast.Python, renpy.ast.Label))):
            # When hide isn't set, some versions of Ren'Py set it to False and
            # some don't set it at all.
            return _MISSING
        if (key in ('attributes', 'temporary_attributes')
                and value is None
                and isinstance(ast, renpy.ast.Say)):
            # When no attributes are set, some versions of Ren'Py set it to None
            # and some don't set it at all.
            return _MISSING
        if (key == 'rollback'
                and value == 'normal'
                and isinstance(ast, renpy.ast.Say)):
            # When rollback is normal, some versions of Ren'Py set it to 'normal'
            # and some don't set it at all.
            return _MISSING
        if (key == 'block'
                and value == []
                and isinstance(ast, renpy.ast.UserStatement)):
            # When there's no block, some versions of Ren'Py set it to None
            # and some don't set it at all.
            return _MISSING
        if (key == 'store'
                and value == 'store'
                and isinstance(ast, renpy.ast.Python)):
            # When a store isn't specified, some versions of Ren'Py set it to
            # "store" and some don't set it at all.
            return _MISSING
        if key == 'translatable' and isinstance(ast, renpy.ast.UserStatement):
            # Old versions of Ren'Py didn't have this attribute, and it's not
            # controllable from the source.
            return _MISSING
        if key == 'hotspot' and isinstance(ast, renpy.sl2.slast.SLDisplayable):
            # Old versions of Ren'Py didn't have this attribute, and it's not
            # controllable from the source.
            return _MISSING
        return value

    def print_object(self, ast):
        # handles the printing of anything unknown which inherits from object.
        # prints the values of relevant attributes in a dictionary-like way
        # it will not print anything which is a bound method or starts with a _
        self.p('<')
        self.p(self.class_name(type(ast)))

        items = []
        for key in dir(ast):
            value = self.get_value(ast, key)
            if value is not _MISSING:
                items.append((key, value))
        if items:
            self.p(' ')
        self.ind(1, items)
        for i, (key, value) in enumerate(items):
            self.p('.')
            self.p(str(key))
            self.p(' = ')
            self.print_ast(value)
            if i+1 != len(items):
                self.p(',')
                self.ind()
        self.ind(-1, items)
        self.p('>')

    def print_pyexpr(self, ast):
        if not self.no_pyexpr:
            self.print_object(ast)
            self.p(' = ')
        self.print_string(ast)

    @staticmethod
    def class_name(cls):
        return f"{getattr(cls, '__module__', '?')}.{getattr(cls, '__name__', '?')}"

    def print_class(self, ast):
        # handles the printing of classes
        self.p('<class ')
        self.p(self.class_name(ast))
        self.p('>')

    def print_string(self, ast):
        # prints the representation of a string. If there are newlines in this string,
        # it will print it as a docstring.
        if '\n' in ast:
            astlist = ast.split('\n')
            self.p('"""')
            self.p(self.escape_string(astlist.pop(0)))
            for item in astlist:
                self.p('\n')
                self.p(self.escape_string(item))
            self.p('"""')
            self.ind()

        else:
            self.p(repr(str(ast)))

    def print_bytes(self, ast):
        # prints the representation of a bytes object. If there are newlines in this string,
        # it will print it as a docstring.
        is_bytearray = isinstance(ast, bytearray)

        if b'\n' in ast:
            astlist = ast.split(b'\n')
            if is_bytearray:
                self.p('bytearray(')
            self.p('b')
            self.p('"""')
            self.p(self.escape_string(astlist.pop(0)))
            for item in astlist:
                self.p('\n')
                self.p(self.escape_string(item))
            self.p('"""')
            if is_bytearray:
                self.p(')')
            self.ind()

        else:
            self.p(repr(ast))

    def escape_string(self, string):
        # essentially the representation of a string without the surrounding quotes
        if isinstance(string, str):
            return repr(str(string))[1:-1]
        elif isinstance(string, bytes):
            return repr(string)[2:-1]
        elif isinstance(string, bytearray):
            return repr(bytes(string))[2:-1]
        else:
            return string

    def print_other(self, ast):
        # used as a last fallback
        self.p(repr(ast))

    def ind(self, diff_indent=0, ast=None):
        # print a newline and indent. diff_indent represents the difference in indentation
        # compared to the last line. it will check the length of ast to determine if it
        # shouldn't indent in case there's only one or zero objects in this object to print
        if ast is None or len(ast) > 1:
            self.indent += diff_indent
            self.p('\n' + self.indentation * self.indent)

    def p(self, string):
        # write the string to the stream
        string = str(string)
        self.linenumber += string.count('\n')
        self.out_file.write(string)
