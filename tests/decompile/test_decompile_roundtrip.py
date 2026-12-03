"""Round-trip tests: decompile, recompile with a real Ren'Py SDK, compare the ASTs.

Skipped unless ``RPA2SRC_TEST_SDK`` names one or more SDK directories (``os.pathsep``
separated), e.g. ``RPA2SRC_TEST_SDK=/opt/renpy-8.3.7-sdk:/opt/renpy-7.4.11-sdk``.

For an SDK whose version has a fixture directory in tests/data/rpyc/ the stored ``.rpyc``
files are used as they are. For any other version the fixture sources of the same major
version are compiled with that SDK first, so the AST format always matches the compiler.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from roundtrip import (
    collect_cases,
    compile_sources,
    find_sdks,
    roundtrip,
    sdk_version,
    version_tuple,
)

DATA = Path(__file__).resolve().parent.parent / "data" / "rpyc"
SDKS = find_sdks()

pytestmark = pytest.mark.skipif(not SDKS, reason="set RPA2SRC_TEST_SDK to run round-trips")


def _fixture_versions() -> list[str]:
    return sorted((p.name for p in DATA.iterdir()
                   if p.is_dir() and version_tuple(p.name) and "-" not in p.name),
                  key=version_tuple)


def _sources_for(version: str) -> tuple[Path, list[str]]:
    """Fixture directory to compile for an SDK without its own fixtures."""
    wanted = version_tuple(version)
    same_major = [v for v in _fixture_versions() if version_tuple(v)[0] == wanted[0]]
    if not same_major:
        pytest.skip(f"no fixture sources for Ren'Py {wanted[0]}.x")
    older = [v for v in same_major if version_tuple(v) <= wanted]
    chosen = (older or same_major)[-1]
    exclude = []
    if wanted >= (8, 5):
        exclude.append("testcases.rpy")  # the old test language was replaced in 8.5
    return DATA / chosen, exclude


@pytest.mark.parametrize("sdk", SDKS, ids=lambda p: sdk_version(p))
def test_roundtrip_fixtures(sdk: Path, tmp_path: Path):
    version = sdk_version(sdk)
    fixtures = DATA / version
    if fixtures.is_dir():
        game = fixtures
    else:
        sources, exclude = _sources_for(version)
        game = compile_sources(sdk, sources, tmp_path, exclude=exclude)
    cases = collect_cases(game)
    assert cases
    results = roundtrip(sdk, cases, tmp_path)
    failures = [f"{r.name}:\n{r.detail}" for r in results if not r.ok]
    assert not failures, "\n\n".join(failures)
