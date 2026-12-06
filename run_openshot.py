"""Launch openshot-qt from source against the locally built libopenshot.

Run with the MSYS2 MinGW64 Python:
    C:\\msys64\\mingw64\\bin\\python.exe run_openshot.py
"""
import os
import runpy
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
INSTALL = os.path.join(ROOT, "install")
QT_SRC = os.path.join(ROOT, "openshot-qt", "src")

# Python 3.8+ ignores PATH when loading extension-module dependencies
os.add_dll_directory(os.path.join(INSTALL, "bin"))
os.add_dll_directory(r"C:\msys64\mingw64\bin")

# The background import worker is a separate process, so tell it where the DLLs are too
os.environ["OPENSHOT_DLL_DIRS"] = os.pathsep.join([os.path.join(INSTALL, "bin"), r"C:\msys64\mingw64\bin"])

sys.path.insert(0, os.path.join(INSTALL, "python"))
sys.path.insert(0, QT_SRC)
os.chdir(QT_SRC)

sys.argv[0] = os.path.join(QT_SRC, "launch.py")
runpy.run_path(sys.argv[0], run_name="__main__")
