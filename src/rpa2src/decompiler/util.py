# Copyright (c) 2014-2024 CensoredUsername, Jackmcbarn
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
# ruff: noqa: SIM114

"""Shared decompiler infrastructure (port of unrpyc ``decompiler/util.py``).

Changes from upstream: output goes to an in-memory buffer, log messages become
structured diagnostics, the "compact" line layout is supported, and unknown nodes are a
hard failure unless the options are permissive.
"""

from __future__ import annotations

import re
from contextlib import contextmanager
from dataclasses import dataclass, field
from io import StringIO
from typing import Any

from rpa2src.diagnostics import Diagnostic, Level

from .errors import DecompileError


@dataclass
class Options:
    """Internal decompilation options shared by all sub-decompilers."""

    indentation: str = "    "
    diagnostics: list[Diagnostic] = field(default_factory=list)
    translator: Any = None
    init_offset: bool = True
    #: normalized: displayable name -> (statement name, 0 | 1 | "many")
    sl_custom_names: dict[str, tuple[str, Any]] = field(default_factory=dict)
    compact: bool = False
    permissive: bool = False
    path: str | None = None

    def diag(self, code: str, level: Level, message: str, line: int | None = None,
             hint: str | None = None) -> None:
        self.diagnostics.append(
            Diagnostic(code, level, message, path=self.path, line=line, hint=hint))


class DecompilerBase:
    def __init__(self, out_file: StringIO | None = None, options: Options | None = None) -> None:
        # the file object that the decompiler outputs to
        self.out_file = out_file if out_file is not None else StringIO()
        # Decompilation options
        self.options = options if options is not None else Options()
        # the string we use for indentation
        self.indentation = self.options.indentation

        # properties used for keeping track of where we are
        # the current (source) line we're writing. In compact layout this is the line the
        # output would be at in preserve layout; only the emitted blank lines differ.
        self.linenumber = 0
        # the indentation level we're at
        self.indent_level = 0
        # a boolean that can be set to make the next call to indent() not insert a newline and
        # indent useful when a child node can continue on the same line as the parent node
        # advance_to_line will also cancel this if it changes the lineno
        self.skip_indent_until_write = False

        # properties used for keeping track what level of block we're in
        self.block_stack: list[Any] = []
        self.index_stack: list[int] = []

        # storage for any stuff that can be emitted whenever we have a blank line
        self.blank_line_queue: list[Any] = []

    def dump(self, ast, indent_level=0, linenumber=1, skip_indent_until_write=False):
        """
        Write the decompiled representation of `ast` into the output buffer
        """
        self.indent_level = indent_level
        self.linenumber = linenumber
        self.skip_indent_until_write = skip_indent_until_write
        if not isinstance(ast, (tuple, list)):
            ast = [ast]
        self.print_nodes(ast)
        return self.linenumber

    @contextmanager
    def increase_indent(self, amount=1):
        self.indent_level += amount
        try:
            yield
        finally:
            self.indent_level -= amount

    def write(self, string):
        """
        Shorthand method for writing `string` to the file
        """
        string = str(string)
        self.linenumber += string.count('\n')
        self.skip_indent_until_write = False
        self.out_file.write(string)

    def write_lines(self, lines):
        """
        Write each line in lines to the file without writing whitespace-only lines
        """
        for line in lines:
            if line == '':
                self.write('\n')
            else:
                self.indent()
                self.write(line)

    def write_python_block(self, pycode, lines):
        """
        rpa2src: write the body of a python block (``lines`` from python_block_lines).

        Ren'Py 8.4+ dedents the whole block, continuation lines of multi-line logical lines
        included, by its common margin (``col_offset``), so those get our indentation too.
        Older versions keep continuation lines verbatim, as does 8.4+ when the margin is 0.
        """
        col_offset = getattr(pycode, "col_offset", None)
        with self.increase_indent():
            if not col_offset:
                self.write_lines(lines)
                return
            pad = self.indentation * self.indent_level
            # col_offset is the block's original absolute margin; the hashcode Ren'Py
            # stores is computed from the un-dedented text, so reuse that margin when it
            # is deeper than the statement itself
            if col_offset > len(self.indentation) * (self.indent_level - 1):
                pad = " " * col_offset
            for line in lines:
                if line == "":
                    self.write("\n")
                elif self.skip_indent_until_write:
                    self.write(line.replace("\n", "\n" + pad))
                else:
                    self.write("\n" + pad + line.replace("\n", "\n" + pad))

    def save_state(self):
        """
        Save our current state.
        """
        state = (self.out_file,
                 self.skip_indent_until_write,
                 self.linenumber,
                 self.block_stack,
                 self.index_stack,
                 self.indent_level,
                 self.blank_line_queue)
        self.out_file = StringIO()
        return state

    def commit_state(self, state):
        """
        Commit changes since a saved state.
        """
        out_file = state[0]
        out_file.write(self.out_file.getvalue())
        self.out_file = out_file

    def rollback_state(self, state):
        """
        Roll back to a saved state.
        """
        (self.out_file,
         self.skip_indent_until_write,
         self.linenumber,
         self.block_stack,
         self.index_stack,
         self.indent_level,
         self.blank_line_queue) = state

    def advance_to_line(self, linenumber):
        # If there was anything that we wanted to do as soon as we found a blank line,
        # try to do it now.
        self.blank_line_queue = [m for m in self.blank_line_queue if m(linenumber)]
        if self.linenumber < linenumber:
            # Stop one line short, since the call to indent() will advance the last line.
            # Note that if self.linenumber == linenumber - 1, this will write the empty string.
            # This is to make sure that skip_indent_until_write is cleared in that case.
            gap = linenumber - self.linenumber - 1
            if self.options.compact:
                # keep a single blank line where the source had any; account for the
                # suppressed ones so the line bookkeeping stays in source coordinates
                self.write("\n" if gap else "")
                self.linenumber += max(gap - 1, 0)
            else:
                self.write("\n" * gap)

    def do_when_blank_line(self, m):
        """
        Do something the next time we find a blank line. m should be a method that takes one
        parameter (the line we're advancing to), and returns whether or not it needs to run
        again.
        """
        self.blank_line_queue.append(m)

    def indent(self):
        """
        Shorthand method for pushing a newline and indenting to the proper indent level
        Setting skip_indent_until_write causes calls to this method to be ignored until something
        calls the write method
        """
        if not self.skip_indent_until_write:
            self.write('\n' + self.indentation * self.indent_level)

    def print_nodes(self, ast, extra_indent=0):
        # This node is a list of nodes
        # Print every node
        with self.increase_indent(extra_indent):
            self.block_stack.append(ast)
            self.index_stack.append(0)

            for i, node in enumerate(ast):
                self.index_stack[-1] = i
                self.print_node(node)

            self.block_stack.pop()
            self.index_stack.pop()

    @property
    def block(self):
        return self.block_stack[-1]

    @property
    def index(self):
        return self.index_stack[-1]

    @property
    def parent(self):
        if len(self.block_stack) < 2:
            return None
        return self.block_stack[-2][self.index_stack[-2]]

    def print_debug(self, message, code="DEC020", level=Level.INFO):
        self.options.diag(code, level, message, line=self.linenumber or None)

    def write_failure(self, message):
        if not self.options.permissive:
            raise DecompileError(message, code="DEC010")
        self.print_debug(message, code="DEC010", level=Level.WARNING)
        self.indent()
        self.write(f'pass # <<<COULD NOT DECOMPILE: {message}>>>')

    def print_unknown(self, ast):
        # If we encounter a placeholder note, print a warning and insert a placeholder
        name = f"{type(ast).__module__}.{type(ast).__name__}"
        self.write_failure(f'Unknown AST node: {name}')

    def print_node(self, ast):
        raise NotImplementedError()


class First:
    # An often used pattern is that on the first item
    # of a loop something special has to be done. This class
    # provides an easy object which on the first access
    # will return True, but any subsequent accesses False
    def __init__(self, yes_value=True, no_value=False):
        self.yes_value = yes_value
        self.no_value = no_value
        self.first = True

    def __call__(self):
        if self.first:
            self.first = False
            return self.yes_value
        else:
            return self.no_value


def reconstruct_paraminfo(paraminfo):
    if paraminfo is None:
        return ""

    rv = ["("]
    sep = First("", ", ")

    if hasattr(paraminfo, 'positional_only'):
        # ren'py 7.5-7.6 and 8.0-8.1, a slightly changed variant of 7.4 and before

        already_accounted = set(name for name, default in paraminfo.positional_only)
        already_accounted.update(name for name, default in paraminfo.keyword_only)
        other = [(name, default)
                 for name, default in paraminfo.parameters
                 if name not in already_accounted]

        for name, default in paraminfo.positional_only:
            rv.append(sep())
            rv.append(name)
            if default is not None:
                rv.append("=")
                rv.append(default)

        if paraminfo.positional_only:
            rv.append(sep())
            rv.append('/')

        for name, default in other:
            rv.append(sep())
            rv.append(name)
            if default is not None:
                rv.append("=")
                rv.append(default)

        if paraminfo.extrapos:
            rv.append(sep())
            rv.append("*")
            rv.append(paraminfo.extrapos)
        elif paraminfo.keyword_only:
            rv.append(sep())
            rv.append("*")

        for name, default in paraminfo.keyword_only:
            rv.append(sep())
            rv.append(name)
            if default is not None:
                rv.append("=")
                rv.append(default)

        if paraminfo.extrakw:
            rv.append(sep())
            rv.append("**")
            rv.append(paraminfo.extrakw)

    elif hasattr(paraminfo, 'extrapos'):
        # ren'py 7.4 and below, python 2 style
        positional = [i for i in paraminfo.parameters if i[0] in paraminfo.positional]
        nameonly = [i for i in paraminfo.parameters if i not in positional]
        for parameter in positional:
            rv.append(sep())
            rv.append(parameter[0])
            if parameter[1] is not None:
                rv.append(f'={parameter[1]}')
        if paraminfo.extrapos:
            rv.append(sep())
            rv.append(f'*{paraminfo.extrapos}')
        if nameonly:
            if not paraminfo.extrapos:
                rv.append(sep())
                rv.append("*")
            for parameter in nameonly:
                rv.append(sep())
                rv.append(parameter[0])
                if parameter[1] is not None:
                    rv.append(f'={parameter[1]}')
        if paraminfo.extrakw:
            rv.append(sep())
            rv.append(f'**{paraminfo.extrakw}')

    else:
        # ren'py 7.7/8.2 and above.
        # positional only, /, positional or keyword, *, keyword only, ***
        # presence of the / is indicated by positional only arguments being present
        # presence of the * (if no *args) are present is indicated by keyword only args
        # being present.
        state = 1  # (0 = positional only, 1 = pos/key, 2 = keyword only)

        for parameter in paraminfo.parameters.values():
            rv.append(sep())
            if parameter.kind == 0:
                # positional only
                state = 0

                rv.append(parameter.name)
                if parameter.default is not None:
                    rv.append(f'={parameter.default}')

            else:
                if state == 0:
                    # insert the / if we had a positional only argument before.
                    state = 1
                    rv.append("/")
                    rv.append(sep())

                if parameter.kind == 1:
                    # positional or keyword
                    rv.append(parameter.name)
                    if parameter.default is not None:
                        rv.append(f'={parameter.default}')

                elif parameter.kind == 2:
                    # *positional
                    state = 2
                    rv.append(f'*{parameter.name}')

                elif parameter.kind == 3:
                    # keyword only
                    if state == 1:
                        # insert the * if we didn't have a *args before
                        state = 2
                        rv.append('*')
                        rv.append(sep())

                    rv.append(parameter.name)
                    if parameter.default is not None:
                        rv.append(f'={parameter.default}')

                elif parameter.kind == 4:
                    # **keyword
                    state = 3
                    rv.append(f'**{parameter.name}')

        # a trailing positional-only group still needs its "/"
        if state == 0:
            rv.append(sep())
            rv.append("/")

    rv.append(")")

    return "".join(rv)


class _LineBreakingList(list):
    """Accumulator for reconstruct_arginfo that can start an argument on a new line."""

    def __init__(self, items, line, indent):
        super().__init__(items)
        self.line = line
        self.indent = indent

    def break_before(self, value):
        """Called after the separator, before the argument (and its ``name=``)."""
        target = getattr(value, "linenumber", None)
        current = self.line + sum(str(item).count("\n") for item in self)
        if isinstance(target, int) and target > current:
            if self and self[-1] == ", ":
                self[-1] = ","  # no trailing blank before the line break
            self.append("\n" * (target - current) + self.indent)


def reconstruct_arginfo(arginfo, line=None, indent=""):
    """
    rpa2src: with ``line`` (the output line the text starts on), arguments whose
    expressions were on later source lines are moved there, as Ren'Py stores those line
    numbers (e.g. for screen language ``use``).
    """
    if arginfo is None:
        return ""

    rv = ["("]
    if line is not None:
        rv = _LineBreakingList(rv, line, indent)
    sep = First("", ", ")

    # ren'py 7.4 and below use arginfo.(arguments, extrapos, extrapw)
    # ren'py 7.5 and above use arginfo.(arguments, starred_indexes, doublestarred_indexes)
    # however, renṕy 8.4 and above do not store starred_indexes, doublestarred_indexes in the pickle
    # so test for both the presence of starred_indexes and extrapos.
    if hasattr(arginfo, 'starred_indexes') or not hasattr(arginfo, 'extrapos'):
        # ren'py 7.5 and above, PEP 448 compliant
        starred = getattr(arginfo, 'starred_indexes', None) or ()
        doublestarred = getattr(arginfo, 'doublestarred_indexes', None) or ()
        for i, (name, val) in enumerate(arginfo.arguments):
            rv.append(sep())
            if isinstance(rv, _LineBreakingList):
                rv.break_before(val)
            if name is not None:
                rv.append(f'{name}=')
            elif i in starred:
                rv.append('*')
            elif i in doublestarred:
                rv.append('**')
            rv.append(val)

    else:
        # ren'py 7.4 and below, python 2 style
        for (name, val) in arginfo.arguments:
            rv.append(sep())
            if name is not None:
                rv.append(f'{name}=')
            rv.append(val)
        if arginfo.extrapos:
            rv.append(sep())
            rv.append(f'*{arginfo.extrapos}')
        if arginfo.extrakw:
            rv.append(sep())
            rv.append(f'**{arginfo.extrakw}')

    rv.append(")")

    return "".join(rv)


def string_escape(s):  # TODO see if this needs to work like encode_say_string elsewhere
    s = s.replace('\\', '\\\\')
    s = s.replace('"', '\\"')
    s = s.replace('\n', '\\n')
    s = s.replace('\t', '\\t')
    return s


# keywords used by ren'py's parser
KEYWORDS = set(['$', 'as', 'at', 'behind', 'call', 'expression', 'hide',
                'if', 'in', 'image', 'init', 'jump', 'menu', 'onlayer',
                'python', 'return', 'scene', 'set', 'show', 'with',
                'while', 'zorder', 'transform'])

word_regexp = '[a-zA-Z_ -�][0-9a-zA-Z_ -�]*'

_RE_CACHE: dict[str, re.Pattern[str]] = {}


def _compile(regexp: str) -> re.Pattern[str]:
    pattern = _RE_CACHE.get(regexp)
    if pattern is None:
        pattern = _RE_CACHE[regexp] = re.compile(regexp, re.DOTALL)
    return pattern


def simple_expression_guard(s):
    # Some things we deal with are supposed to be parsed by
    # ren'py's Lexer.simple_expression but actually cannot
    # be parsed by it. figure out if this is the case
    # a slightly more naive approach would be to check
    # for spaces in it and surround it with () if necessary
    # but we're not naive
    s = s.strip()

    if Lexer(s).simple_expression():
        return s
    else:
        return f'({s})'


def split_logical_lines(s):
    return Lexer(s).split_logical_lines()


def python_block_lines(code):
    """Logical lines of the body of a ``python:`` block, or None for a one-line ``$``.

    rpa2src: Ren'Py pads the stored source so that its first line is the statement line:
    ``"\n"`` before 8.4, possibly ``"<indent>\n"`` since 8.4. When Ren'Py 8.4+ could not
    dedent the block (``col_offset == 0``) the code keeps its absolute indentation, which is
    stripped here so the caller can re-indent the block.
    """
    if not code or code[0] not in " \t\n":
        return None
    newline = code.find("\n")
    if newline == -1 or code[:newline].strip():
        return None
    lines = split_logical_lines(code[newline + 1:])
    prefix = ""
    for line in lines:
        if line.strip():
            prefix = line[:len(line) - len(line.lstrip(" \t"))]
            break
    if not prefix:
        return lines
    return [line[len(prefix):] if line.startswith(prefix) else
            ("" if not line.strip() else line) for line in lines]


class Lexer:
    # special lexer for simple_expressions the ren'py way
    # false negatives aren't dangerous. but false positives are
    def __init__(self, string):
        self.pos = 0
        self.length = len(string)
        self.string = string

    def re(self, regexp):
        # see if regexp matches at self.string[self.pos].
        # if it does, increment self.pos
        if self.length == self.pos:
            return None

        match = _compile(regexp).match(self.string, self.pos)
        if not match:
            return None

        self.pos = match.end()
        return match.group(0)

    def eol(self):
        # eat the next whitespace and check for the end of this simple_expression
        self.re(r"(\s+|\\\n)+")
        return self.pos >= self.length

    def match(self, regexp):
        # strip whitespace and match regexp
        self.re(r"(\s+|\\\n)+")
        return self.re(regexp)

    def python_string(self, clear_whitespace=True):
        # parse strings the ren'py way (don't parse docstrings, no b/r in front allowed)
        # edit: now parses docstrings correctly. There was a degenerate case where
        # '''string'string''' would result in issues
        if clear_whitespace:
            return self.match(r"""(u?(?P<a>"(?:"")?|'(?:'')?).*?(?<=[^\\])(?:\\\\)*(?P=a))""")
        else:
            return self.re(r"""(u?(?P<a>"(?:"")?|'(?:'')?).*?(?<=[^\\])(?:\\\\)*(?P=a))""")

    def container(self):
        # parses something enclosed by [], () or {}'s. keyword something
        containers = {"{": "}", "[": "]", "(": ")"}
        if self.eol():
            return None

        c = self.string[self.pos]
        if c not in containers:
            return None
        self.pos += 1

        c = containers[c]

        while not self.eol():
            if c == self.string[self.pos]:
                self.pos += 1
                return True

            if self.python_string() or self.container():
                continue

            self.pos += 1

        return None

    def number(self):
        # parses a number, float or int (but not forced long)
        return self.match(r'(\+|\-)?(\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?')

    def word(self):
        # parses a word
        return self.match(word_regexp)

    def name(self):
        # parses a word unless it's in KEYWORDS.
        pos = self.pos
        word = self.word()

        if word in KEYWORDS:
            self.pos = pos
            return None

        return word

    def simple_expression(self):
        # check if there's anything in here actually
        if self.eol():
            return False

        # parse anything which can be called or have attributes requested
        if not (self.python_string()
                or self.number()
                or self.container()
                or self.name()):
            return False

        while not self.eol():

            # if the previous was followed by a dot, there should be a word after it
            if self.match(r'\.'):
                if not self.name():
                    # ren'py errors here. I just stop caring
                    return False

                continue

            # parses slices, function calls, and postfix {}
            if self.container():
                continue

            break

            # are we at the end of the simple expression?
        return self.eol()

    def split_logical_lines(self):
        # split a sequence in logical lines
        # this behaves similarly to .splitlines() which will ignore
        # a trailing \n
        lines = []

        contained = 0

        startpos = self.pos

        while self.pos < self.length:
            c = self.string[self.pos]

            if (c == '\n'
                    and not contained
                    and (not self.pos or self.string[self.pos - 1] != '\\')):
                lines.append(self.string[startpos:self.pos])
                # the '\n' is not included in the emitted line
                self.pos += 1
                startpos = self.pos
                continue

            if c in ('(', '[', '{'):
                contained += 1
                self.pos += 1
                continue

            if c in (')', ']', '}') and contained:
                contained -= 1
                self.pos += 1
                continue

            if c == '#':
                self.re("[^\n]*")
                continue

            if self.python_string(False):
                continue

            self.re(r'\w+| +|.')  # consume a word, whitespace or one symbol

        if self.pos != startpos:
            lines.append(self.string[startpos:])
        return lines


# Versions of Ren'Py prior to 6.17 put trailing whitespace on the end of
# simple_expressions. This class attempts to preserve the amount of
# whitespace if possible.
class WordConcatenator:
    def __init__(self, needs_space, reorderable=False):
        self.words = []
        self.needs_space = needs_space
        self.reorderable = reorderable

    def append(self, *args):
        self.words.extend(i for i in args if i)

    def join(self):
        if not self.words:
            return ''
        if self.reorderable and self.words[-1][-1] == ' ':
            for i in range(len(self.words) - 1, -1, -1):
                if self.words[i][-1] != ' ':
                    self.words.append(self.words.pop(i))
                    break
        last_word = self.words[-1]
        self.words = [x[:-1] if x[-1] == ' ' else x for x in self.words[:-1]]
        self.words.append(last_word)
        rv = (' ' if self.needs_space else '') + ' '.join(self.words)
        self.needs_space = rv[-1] != ' '
        return rv


# Dict subclass for aesthetic dispatching. use @Dispatcher(data) to dispatch
class Dispatcher(dict):
    def __call__(self, name):
        def closure(func):
            self[name] = func
            return func
        return closure


# ren'py string handling
def encode_say_string(s):
    """
    Encodes a string in the format used by Ren'Py say statements.
    """

    s = s.replace("\\", "\\\\")
    s = s.replace("\n", "\\n")
    s = s.replace("\"", "\\\"")
    s = re.sub(r'(?<= ) ', '\\ ', s)

    return "\"" + s + "\""


# Adapted from Ren'Py's Say.get_code
def say_get_code(ast, inmenu=False):
    rv = []

    if ast.who:
        rv.append(ast.who)

    if hasattr(ast, 'attributes') and ast.attributes is not None:
        rv.extend(ast.attributes)

    if hasattr(ast, 'temporary_attributes') and ast.temporary_attributes is not None:
        rv.append("@")
        rv.extend(ast.temporary_attributes)

    # no dialogue_filter applies to us

    rv.append(encode_say_string(ast.what))

    if not ast.interact and not inmenu:
        rv.append("nointeract")

    # explicit_identifier was only added in 7.7/8.2.
    if hasattr(ast, 'explicit_identifier') and ast.explicit_identifier:
        rv.append("id")
        rv.append(ast.identifier)
    # identifier was added in 7.4.1. But the way ren'py processed it
    # means it doesn't stored it in the pickle unless explicitly set
    elif hasattr(ast, 'identifier') and ast.identifier is not None:
        rv.append("id")
        rv.append(ast.identifier)

    if hasattr(ast, 'arguments') and ast.arguments is not None:
        rv.append(reconstruct_arginfo(ast.arguments))

    if ast.with_:
        rv.append("with")
        rv.append(ast.with_)

    return " ".join(rv)
