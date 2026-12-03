# Copyright (c) 2015-2024 CensoredUsername
# Copyright (c) 2026 rpa2src contributors
# SPDX-License-Identifier: MIT  (full text: THIRD_PARTY_NOTICES.md)

"""Name references to Ren'Py classes (replaces unrpyc's ``magic.fake_package("renpy")``).

``renpy.ast.Say`` here is a :class:`~rpa2src.formats.safepickle.NameRef`: it compares and
hashes equal to the fake class the safe unpickler produced for ``renpy.ast.Say`` and works
with ``isinstance``. Nothing is installed in ``sys.modules``.
"""

from __future__ import annotations

from typing import Any

from rpa2src.formats.safepickle import NameRef

renpy = NameRef("renpy")

#: both PyExpr locations (renpy.ast before 8.4, renpy.astsupport since)
PYEXPR_TYPES = (renpy.ast.PyExpr, renpy.astsupport.PyExpr)


def is_pyexpr(obj: Any) -> bool:
    return isinstance(obj, PYEXPR_TYPES)
