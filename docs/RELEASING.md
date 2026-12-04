# Releasing

Releases are built by `.github/workflows/release.yml` from a tag.

1. Make sure CI is green on `main` (unit tests on three OSes, golden round trips with
   every supported SDK).
2. Set the version in `pyproject.toml` **and** `src/rpa2src/__init__.py` (`1.0.0`,
   `1.1.0rc1`, …) and commit.
3. Tag and push: `git tag v1.0.0 && git push origin v1.0.0`. Or publish a release on
   github.com with a new tag `v1.0.0` on `main` (tick "Set as a pre-release" for a version
   with letters); the workflow then adds the files to that release.

The workflow then:

- checks that the tag matches the package version;
- builds the sdist and the wheel, installs the wheel in a clean environment and runs
  `packaging/smoke.py` against it;
- builds standalone binaries with PyInstaller (`packaging/rpa2src.spec`) for linux-x64
  (built on Ubuntu 22.04 for an older glibc), windows-x64, macos-arm64 and macos-x64, and
  smoke-tests each one: version, `inspect`, a `convert` with worker processes, the
  injector template, `plugins`;
- publishes the sdist and wheel to PyPI with trusted publishing (the `pypi` environment;
  configure the publisher on PyPI once: repository `osp54/rpa2src`, workflow
  `release.yml`, environment `pypi`);
- creates the GitHub release with the binaries, the sdist, the wheel and `SHA256SUMS`.
  A version with letters (`1.1.0rc1`) is marked as a pre-release.

Running the workflow by hand, or pushing a change to `packaging/`, builds and tests
everything without publishing.

## Compatibility promises from 1.0

- The names in `rpa2src.__all__` and the `rpa2src.plugins` interface follow semantic
  versioning ([API.md](API.md), `tests/unit/test_api.py`).
- Diagnostic codes keep their meaning and level; new problems get new codes
  ([DIAGNOSTICS.md](DIAGNOSTICS.md), `tests/unit/test_diagnostic_codes.py`).
- Exit codes, JSON schemas (`rpa2src.*/N`) and the manifest format change only with a new
  schema number.
