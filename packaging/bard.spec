# PyInstaller spec for the BARD app (#132). One folder (fast start, no unpacking each run),
# Python bundled. Build from the repo root:  pyinstaller --noconfirm packaging/bard.spec
#
# OCR and search by meaning are NOT bundled: their libraries (PyTorch, transformers, ONNX) are
# gigabytes. The app's Settings page explains that and offers the model download only where the
# Python extra exists. The excludes below keep PyInstaller from pulling them in just because
# they are installed in the build environment.
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = Path(SPECPATH).parent  # noqa: F821  (SPECPATH is set by PyInstaller)
WINDOWED = sys.platform in ("win32", "darwin")  # Linux keeps a console so errors are visible

EXCLUDES = [
    "torch", "torchvision", "transformers", "huggingface_hub", "safetensors", "tokenizers",
    "fastembed", "onnxruntime", "numpy", "PIL", "pypdfium2", "sympy", "scipy", "pandas",
    "tkinter", "pytest", "behave", "ruff", "IPython",
]

a = Analysis(  # noqa: F821
    [str(ROOT / "packaging" / "bard_launch.py")],
    pathex=[str(ROOT / "code" / "backend" / "src"), str(ROOT / "code" / "frontend" / "src")],
    datas=collect_data_files("bard_web"),  # the page's templates, stylesheet and scripts
    hiddenimports=collect_submodules("bard") + collect_submodules("bard_web"),
    excludes=EXCLUDES,
    noarchive=False,
)
pyz = PYZ(a.pure)  # noqa: F821
exe = EXE(  # noqa: F821
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="BARD",
    console=not WINDOWED,
    icon=str(ROOT / "packaging" / ("bard.ico" if sys.platform == "win32" else "bard.png"))
    if sys.platform != "darwin" else None,
)
coll = COLLECT(exe, a.binaries, a.datas, name="BARD")  # noqa: F821
if sys.platform == "darwin":
    app = BUNDLE(  # noqa: F821
        coll, name="BARD.app", bundle_identifier="edu.wsu.cpts322.bard",
        info_plist={"CFBundleShortVersionString": "0.1.0", "LSUIElement": False},
    )
