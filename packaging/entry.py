"""Entry point of the standalone binary (PyInstaller).

freeze_support() lets worker processes (decompilation runs in a process pool) start from
the frozen executable on Windows and macOS, where they are spawned rather than forked.
"""

import multiprocessing

from rpa2src.cli.main import main

if __name__ == "__main__":
    multiprocessing.freeze_support()
    raise SystemExit(main())
