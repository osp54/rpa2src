"""Checks decompiled Python modules against their bytecode, inside the target interpreter.

This file is run as a script by the Python the bytecode was compiled for (usually the one
in the game's Ren'Py SDK), so it is written for Python 2.7 and 3.x alike and only uses
built-ins and ``marshal``: the 6.x SDKs ship a stripped standard library. It compiles
the source (``compile`` never runs it) and compares the code objects recursively,
ignoring what depends on the layout of the file: line tables, first line numbers, file
names. Every optimization level is tried (``python -O`` removes asserts and docstrings).

- ``identical``: the bytecode is the same;
- ``equivalent``: the same once unreachable instructions are dropped (decompilers like
  ``else:`` after ``return``, which costs a dead jump), along with ``NOP`` and
  ``EXTENDED_ARG``, and jumps are compared by the instruction they lead to. Constants,
  names and every reachable instruction still have to match exactly, but for the line
  number a class body stores in ``__firstlineno__`` (Python 3.13+).

Input: a file with one ``<pyc path>\\t<py path>`` pair per line (UTF-8).
Output: one line per pair, ``OK\\t<py path>\\t<identical|equivalent> <optimize>``,
``DIFF\\t<py path>\\t<where>`` or ``ERROR\\t<py path>\\t<message>``.
"""

import marshal
import sys

_ATTRS = ("co_argcount", "co_posonlyargcount", "co_kwonlyargcount", "co_nlocals",
          "co_flags", "co_code", "co_names", "co_varnames", "co_freevars", "co_cellvars",
          "co_name", "co_qualname", "co_exceptiontable", "co_stacksize")

try:
    from importlib.util import MAGIC_NUMBER as _MAGIC
    _HEADER = 16 if sys.version_info >= (3, 7) else 12
    _LEVELS = (0, 1, 2)
except ImportError:  # Python 2
    import imp
    _MAGIC = imp.get_magic()
    _HEADER = 8
    _LEVELS = (None,)

_CODE = type(compile("", "", "exec"))


_TERMINAL = frozenset((
    "RETURN_VALUE", "RETURN_CONST", "RAISE_VARARGS", "RERAISE", "JUMP_ABSOLUTE",
    "JUMP_FORWARD", "JUMP_BACKWARD", "JUMP_BACKWARD_NO_INTERRUPT", "JUMP",
    "JUMP_NO_INTERRUPT", "BREAK_LOOP", "CONTINUE_LOOP"))
_DROPPED = frozenset(("NOP", "EXTENDED_ARG", "CACHE"))


def _raw_instructions(code):
    """[(offset, opname, arg, jump target offset or None)]"""
    try:
        import dis
    except ImportError:  # the 6.x SDKs: only .pyo files, which plain `python` ignores
        dis = None
    if hasattr(dis, "get_instructions"):
        jumps = set(dis.hasjrel) | set(dis.hasjabs) | set(getattr(dis, "hasjump", ()))
        return [(i.offset, i.opname, i.arg, i.argval if i.opcode in jumps else None)
                for i in dis.get_instructions(code)]
    opcode = _py2_opcodes()
    co = bytearray(code.co_code)
    out = []
    i, ext, start = 0, 0, None
    while i < len(co):
        op = co[i]
        if start is None:
            start = i
        i += 1
        arg = None
        if op >= opcode.HAVE_ARGUMENT:
            arg = co[i] + co[i + 1] * 256 + ext
            i += 2
            ext = 0
            if op == opcode.EXTENDED_ARG:
                ext = arg * 65536
                continue
        target = None
        if op in opcode.hasjrel:
            target = i + arg
        elif op in opcode.hasjabs:
            target = arg
        out.append((start, opcode.opname[op], arg, target))
        start = None
    return out


class _Py27Opcodes(object):
    """The opcode tables of Python 2.7, for SDKs whose stdlib only has .pyo files."""
    HAVE_ARGUMENT = 90
    EXTENDED_ARG = 145
    hasjrel = (93, 110, 120, 121, 122, 143)
    hasjabs = (111, 112, 113, 114, 115, 119)
    opname = ["<%d>" % i for i in range(256)]
    for _op, _name in ((9, "NOP"), (80, "BREAK_LOOP"), (83, "RETURN_VALUE"),
                       (110, "JUMP_FORWARD"), (113, "JUMP_ABSOLUTE"),
                       (119, "CONTINUE_LOOP"), (130, "RAISE_VARARGS"),
                       (145, "EXTENDED_ARG")):
        opname[_op] = _name


def _py2_opcodes():
    try:
        import opcode
        return opcode
    except ImportError:
        return _Py27Opcodes


def _handlers(code):
    """3.11+: the exception table as (start, end, target, depth, lasti) offsets."""
    if not getattr(code, "co_exceptiontable", None):
        return []
    import dis
    return [(e.start, e.end, e.target, e.depth, e.lasti)
            for e in dis.Bytecode(code).exception_entries]


def _normalized(code):
    """The reachable instructions, with jumps and handlers pointing at their index."""
    raw = _raw_instructions(code)
    handlers = _handlers(code)
    index = dict((ins[0], n) for n, ins in enumerate(raw))
    reachable = set()
    todo = [0] + [index[h[2]] for h in handlers if h[2] in index]
    while todo:
        n = todo.pop()
        while 0 <= n < len(raw) and n not in reachable:
            reachable.add(n)
            _offset, opname, _arg, target = raw[n]
            if target is not None and target in index:
                todo.append(index[target])
            if opname in _TERMINAL:
                break
            n += 1
    kept = [n for n in range(len(raw)) if n in reachable and raw[n][1] not in _DROPPED]
    # an offset leads to the first kept instruction at or after it
    label = {}
    k = len(kept)
    for n in range(len(raw) - 1, -1, -1):
        if n in reachable and raw[n][1] not in _DROPPED:
            k = kept.index(n)
        label[raw[n][0]] = k
    end = len(kept)

    def at(offset):
        return label.get(offset, end)

    body = []
    for n in kept:
        _offset, opname, arg, target = raw[n]
        body.append((opname, ("->", at(target)) if target is not None else arg))
    # 3.13+: a class body stores its first line number, ``__firstlineno__ = <int>``
    lines = set()
    for n in range(1, len(body)):
        opname, arg = body[n]
        if (opname == "STORE_NAME" and arg is not None and arg < len(code.co_names)
                and code.co_names[arg] == "__firstlineno__"
                and body[n - 1][0] in ("LOAD_CONST", "LOAD_SMALL_INT")):
            if body[n - 1][0] == "LOAD_CONST":
                lines.add(body[n - 1][1])
            body[n - 1] = (body[n - 1][0], "line")
    table = [(at(a), at(b), at(t), depth, lasti) for a, b, t, depth, lasti in handlers]
    return body, table, lines


def _const_diff(a, b, where, loose):
    if type(a) is not type(b):
        return where
    if isinstance(a, _CODE):
        return _code_diff(a, b, where + "/" + a.co_name, loose)
    if isinstance(a, tuple):
        if len(a) != len(b):
            return where
        for i in range(len(a)):
            d = _const_diff(a[i], b[i], "%s[%d]" % (where, i), loose)
            if d:
                return d
        return None
    if isinstance(a, (float, complex)):
        return None if repr(a) == repr(b) else where  # -0.0, nan
    return None if a == b else where


def _code_diff(a, b, where, loose=False):
    for attr in _ATTRS:
        if loose and attr in ("co_code", "co_exceptiontable", "co_stacksize"):
            continue
        if getattr(a, attr, None) != getattr(b, attr, None):
            return where + "." + attr
    if loose:
        na, nb = _normalized(a), _normalized(b)
        if na[0] != nb[0]:
            for n in range(min(len(na[0]), len(nb[0]))):
                if na[0][n] != nb[0][n]:
                    return "%s.co_code[instruction %d: %s]" % (where, n, na[0][n][0])
            return where + ".co_code[length]"
        if na[1] != nb[1]:
            return where + ".co_exceptiontable"
        lines = na[2] | nb[2]
        if lines:  # line numbers, not constants of the program
            ca = tuple(None if i in lines else c for i, c in enumerate(a.co_consts))
            cb = tuple(None if i in lines else c for i, c in enumerate(b.co_consts))
            return _const_diff(ca, cb, where + ".co_consts", loose)
    return _const_diff(a.co_consts, b.co_consts, where + ".co_consts", loose)


def _compile(source, filename, level):
    if level is None:
        return compile(source, filename, "exec", 0, True)
    return compile(source, filename, "exec", 0, True, level)


def check(pyc, py):
    f = open(pyc, "rb")
    data = f.read()
    f.close()
    if data[:4] != _MAGIC:
        return "ERROR", "the bytecode is for another version of Python"
    original = marshal.loads(data[_HEADER:])
    f = open(py, "rb")
    source = f.read()
    f.close()
    try:
        compiled = [(level, _compile(source, original.co_filename, level))
                    for level in _LEVELS]
    except SyntaxError as e:
        return "ERROR", "syntax error, line %s: %s" % (e.lineno, e.msg)
    first = None
    for level, code in compiled:
        if _code_diff(original, code, "<module>") is None:
            return "OK", "identical %s" % level
    for level, code in compiled:
        d = _code_diff(original, code, "<module>", loose=True)
        if d is None:
            return "OK", "equivalent %s" % level
        first = first or d
    return "DIFF", first


def main(listing):
    f = open(listing, "rb")
    data = f.read()
    f.close()
    if not isinstance(data, str):  # Python 3; Python 2 keeps bytes, which needs no codecs
        data = data.decode("utf-8")
    pairs = data.splitlines()
    for line in pairs:
        if not line.strip():
            continue
        pyc, py = line.split("\t")
        try:
            status, detail = check(pyc, py)
        except Exception as e:  # anything in one file must not stop the others
            status, detail = "ERROR", "%s: %s" % (type(e).__name__, e)
        detail = " ".join(str(detail).split())
        out = "%s\t%s\t%s\n" % (status, py, detail)
        sys.stdout.write(out)
        sys.stdout.flush()


if __name__ == "__main__":
    main(sys.argv[1])
