# PyInstaller spec for the Canvas Getter app (#132). One folder (fast start, no unpacking each run),
# Python bundled. Build from the repo root:  pyinstaller --noconfirm packaging/canvas-getter.spec
#
# Search by meaning IS bundled (#132: always included, always on): fastembed, ONNX Runtime,
# NumPy, tokenizers, huggingface_hub and Pillow (fastembed imports it), about 120 MB more
# unpacked. Its model (about 67 MB) is not: first-time setup downloads it.
# OCR is NOT bundled: PyTorch and transformers are gigabytes. The app's Settings page explains
# that and what to do instead. The excludes below keep PyInstaller from pulling them in just
# because they are installed in the build environment.
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules, copy_metadata

ROOT = Path(SPECPATH).parent  # noqa: F821  (SPECPATH is set by PyInstaller)
WINDOWED = sys.platform in ("win32", "darwin")  # Linux keeps a console so errors are visible

EXCLUDES = [
    "torch", "torchvision", "transformers", "safetensors", "pypdfium2", "sympy", "scipy", "pandas",
    "tkinter", "pytest", "behave", "ruff", "IPython",
]
SEMANTIC = ["fastembed", "onnxruntime", "tokenizers", "huggingface_hub", "py_rust_stemmers"]

a = Analysis(  # noqa: F821
    [str(ROOT / "packaging" / "canvas_getter_launch.py")],
    pathex=[str(ROOT / "code" / "backend" / "src")],
    # the page's templates, stylesheet and scripts; fastembed's own data and package metadata
    datas=collect_data_files("canvas_getter.web") + collect_data_files("fastembed")
    + [m for name in SEMANTIC for m in copy_metadata(name)],
    # fastembed is imported only inside functions (semantic.py), so name it and its parts here
    hiddenimports=collect_submodules("canvas_getter")
    + collect_submodules("fastembed") + ["onnxruntime", "tokenizers", "py_rust_stemmers"],
    excludes=EXCLUDES,
    noarchive=False,
)
pyz = PYZ(a.pure)  # noqa: F821
exe = EXE(  # noqa: F821
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="CanvasGetter",
    console=not WINDOWED,
    icon=str(ROOT / "packaging" / ("canvas-getter.ico" if sys.platform == "win32" else "canvas-getter.png"))
    if sys.platform != "darwin" else None,
)
coll = COLLECT(exe, a.binaries, a.datas, name="CanvasGetter")  # noqa: F821
if sys.platform == "darwin":
    app = BUNDLE(  # noqa: F821
        coll, name="CanvasGetter.app", bundle_identifier="edu.wsu.cpts322.canvas-getter",
        # the file is CanvasGetter.app; these are the name macOS shows people
        info_plist={"CFBundleName": "Canvas Getter", "CFBundleDisplayName": "Canvas Getter",
                    "CFBundleShortVersionString": "0.1.0", "LSUIElement": False},
    )
