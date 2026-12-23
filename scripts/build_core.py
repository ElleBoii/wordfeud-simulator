"""Bygger C++-motorn (wfcore/) till Python-modulen wfengine/_wfcore*.pyd.

Kräver Visual Studio Build Tools (C++) och `python -m pip install pybind11 setuptools`.
Kör:  python scripts/build_core.py
Utan modulen används Python-motorn som vanligt.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    try:
        from pybind11.setup_helpers import Pybind11Extension
        from setuptools import setup
    except ImportError:
        print("Saknar pybind11/setuptools – kör: python -m pip install pybind11 setuptools")
        return 1
    src = ROOT / "wfcore"
    msvc = sys.platform == "win32"
    ext = Pybind11Extension(
        "_wfcore",
        [str(src / "module.cpp")],
        include_dirs=[str(src)],
        cxx_std=20,
        extra_compile_args=["/O2", "/utf-8"] if msvc else ["-O3"],
    )
    setup(
        name="wfcore",
        ext_modules=[ext],
        packages=[],
        py_modules=[],
        script_args=["build_ext", "--build-lib", str(ROOT / "wfengine"),
                     "--build-temp", str(ROOT / "build" / "wfcore"), "--force"],
    )
    built = sorted((ROOT / "wfengine").glob("_wfcore*"))
    print("Klar:", ", ".join(p.name for p in built))
    return 0


if __name__ == "__main__":
    sys.exit(main())
