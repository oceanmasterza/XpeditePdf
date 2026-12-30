"""Dispatch Windows multiprocessing children before Qt initialises.

PyInstaller executes custom runtime hooks before automatically added hooks.
The child only needs Win32 spawn, MuPDF and its document dependencies.
The desktop continues through the normal PyInstaller and app hooks.
"""

import sys


def _dispatch():
    import os

    # Clear inherited diagnostic file destinations before any engine import,
    # including the first desktop process and early multiprocessing imports.
    os.environ.pop("PYMUPDF_MESSAGE", None)
    os.environ.pop("PYMUPDF_LOG", None)
    if sys.platform == "win32" and sys.argv[1:2] == ["--multiprocessing-fork"]:
        import multiprocessing

        multiprocessing.freeze_support()


_dispatch()
del _dispatch
