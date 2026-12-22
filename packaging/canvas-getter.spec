# PyInstaller spec for the Canvas Getter app (#132). One folder (fast start, no unpacking each run),
# Python bundled. Build from the repo root:  pyinstaller --noconfirm packaging/canvas-getter.spec
#
# Search by meaning IS bundled (#132: always included, always on): fastembed, ONNX Runtime,
# NumPy, tokenizers, huggingface_hub and Pillow (fastembed imports it), about 120 MB more
# unpacked. Its model (about 67 MB) is not: first-time setup downloads it.
# The light OCR engine IS bundled (#136): RapidOCR with its three models, OpenCV and pypdfium2.
# The accurate one is not bundled (PyTorch and transformers are gigabytes): the app says it comes in
# a later update. The excludes below keep PyInstaller from pulling PyTorch in just because it is
# installed in the build environment.
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules, copy_metadata

ROOT = Path(SPECPATH).parent  # noqa: F821  (SPECPATH is set by PyInstaller)
WINDOWED = sys.platform in ("win32", "darwin")  # Linux keeps a console so errors are visible

EXCLUDES = [
    "torch", "torchvision", "transformers", "safetensors", "sympy", "scipy", "pandas",
    "tkinter", "pytest", "behave", "ruff", "IPython",
]
SEMANTIC = ["fastembed", "onnxruntime", "tokenizers", "huggingface_hub", "py_rust_stemmers"]

# The MCP connector's own needs (ai_connector.serve imports these inside the function). Not
# collect_submodules("mcp"): that pulls in mcp.cli, which needs packages the app does not use.
CONNECTOR = ["mcp.server", "mcp.server.stdio", "mcp.types", "mcp_types", "anyio._backends._asyncio",
             "jsonschema"]
CONNECTOR_METADATA = ["mcp", "mcp-types"]


# rapidocr's models and settings files; its parts are imported by name at run time
OCR_DATA = collect_data_files("rapidocr", excludes=["inference_engine/pytorch/**"]) + copy_metadata("rapidocr")
OCR = ["rapidocr", "cv2", "pyclipper", "shapely", "pypdfium2", "pypdfium2_raw"] + collect_submodules(
    "rapidocr", filter=lambda name: not any(part in name for part in ("pytorch", "paddle", "openvino",
                                                                      "tensorrt", ".mnn")))


def analysis(script):
    return Analysis(  # noqa: F821
        [str(ROOT / "packaging" / script)],
        pathex=[str(ROOT / "code" / "backend" / "src")],
        # the page's templates, stylesheet and scripts; fastembed's own data and package metadata
        datas=collect_data_files("canvas_getter.web") + collect_data_files("fastembed")
        + [m for name in SEMANTIC + CONNECTOR_METADATA for m in copy_metadata(name)]
        + OCR_DATA + collect_data_files("pypdfium2_raw") + collect_data_files("pypdfium2"),
        # fastembed is imported only inside functions (semantic.py), so name it and its parts here
        hiddenimports=collect_submodules("canvas_getter") + CONNECTOR
        + collect_submodules("fastembed") + ["onnxruntime", "tokenizers", "py_rust_stemmers"] + OCR,
        excludes=EXCLUDES,
        noarchive=False,
    )


def program(a, name, console):
    return EXE(  # noqa: F821
        PYZ(a.pure), a.scripts, [],  # noqa: F821
        exclude_binaries=True,
        name=name,
        console=console,
        icon=str(ROOT / "packaging" / ("canvas-getter.ico" if sys.platform == "win32" else "canvas-getter.png"))
        if sys.platform != "darwin" else None,
    )


a = analysis("canvas_getter_launch.py")
connector = analysis("canvas_getter_mcp_launch.py")
exe = program(a, name="CanvasGetter", console=not WINDOWED)
# console on every system: an AI app talks to it over stdin and stdout
mcp_exe = program(connector, name="canvas-getter-mcp", console=True)
# one folder, the libraries shared. The app goes last: COLLECT (and so the Mac .app) takes its
# console setting from the last program.
coll = COLLECT(mcp_exe, connector.binaries, connector.datas,  # noqa: F821
               exe, a.binaries, a.datas, name="CanvasGetter")
if sys.platform == "darwin":
    app = BUNDLE(  # noqa: F821
        coll, name="CanvasGetter.app", bundle_identifier="edu.wsu.cpts322.canvas-getter",
        # the file is CanvasGetter.app; these are the name macOS shows people
        info_plist={"CFBundleName": "Canvas Getter", "CFBundleDisplayName": "Canvas Getter",
                    "CFBundleShortVersionString": "0.2.0", "LSUIElement": False,
                    # the connector is a console program; the app must still show in the Dock
                    "LSBackgroundOnly": False, "CFBundleExecutable": "CanvasGetter"},
    )
