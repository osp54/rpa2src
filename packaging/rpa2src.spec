# PyInstaller spec for the standalone rpa2src binary: `pyinstaller packaging/rpa2src.spec`
# (from the repository root, with rpa2src installed in the build environment).
# ruff: noqa
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

a = Analysis(
    ["entry.py"],
    # payload.rpy (the injector template) and other package data
    # pyc/verifier.py is also data: it runs in the game's Python (verifier_script())
    datas=collect_data_files("rpa2src")
    + collect_data_files("rpa2src", include_py_files=True, includes=["pyc/verifier.py"]),
    # modules imported lazily (rpa2src.__getattr__, CLI commands, plugins)
    hiddenimports=collect_submodules("rpa2src"),
    excludes=["tkinter", "unittest", "pydoc", "test"],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    name="rpa2src",
    console=True,
    upx=False,
)
