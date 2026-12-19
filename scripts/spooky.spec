# PyInstaller spec for the installed Spooky: a one-folder build, build\dist\Spooky\Spooky.exe.
# Run it through scripts\build_installer.ps1, which first writes build\build_settings.json,
# build\spooky.ico and the comtypes wrappers this file picks up.
#
# One folder rather than one file: Spooky starts at sign-in and must start fast (a one-file
# exe unpacks itself to %TEMP% at every launch), and Qt's DLLs stay separate, replaceable
# files, as the LGPL asks.

import importlib.util
import tomllib
from pathlib import Path

from PyInstaller.utils.hooks import collect_dynamic_libs, collect_submodules, collect_data_files, copy_metadata
from PyInstaller.utils.win32.versioninfo import (
    FixedFileInfo,
    StringFileInfo,
    StringStruct,
    StringTable,
    VarFileInfo,
    VarStruct,
    VSVersionInfo,
)

repository_root_directory = Path(SPECPATH).parent
build_directory = repository_root_directory / "build"

app_version = tomllib.loads((repository_root_directory / "pyproject.toml").read_text("utf-8"))["project"]["version"]
version_numbers = tuple(int(part) for part in app_version.split(".")) + (0,) * (4 - len(app_version.split(".")))

hidden_imports = [
    # pynput picks its Windows backend by name at runtime, which PyInstaller cannot see.
    "pynput.keyboard._win32",
    "pynput.mouse._win32",
    # livekit finds livekit_ffi.dll through importlib.resources on this package.
    "livekit.rtc.resources",
    # The WinRT projections import their native parts dynamically.
    *collect_submodules("winrt"),
    # Generated into the build venv by build_steps.py generate-com-wrappers.
    *collect_submodules("comtypes.gen"),
]
binaries = [*collect_dynamic_libs("livekit")]
datas = [
    # The public settings the installed app runs with. Never a .env.
    (str(build_directory / "build_settings.json"), "."),
]

# Whisper needs the bundled Silero detector and the native inference and media libraries.
datas += collect_data_files("faster_whisper") + copy_metadata("faster-whisper")
for package in ("ctranslate2", "onnxruntime", "av"):
    binaries += collect_dynamic_libs(package)

if importlib.util.find_spec("vosk"):
    hidden_imports.append("vosk")
    binaries += collect_dynamic_libs("vosk")
# The vosk model, when it has been put in models\ before the build; otherwise the app
# downloads it once when hands-free is enabled. The app looks for it at PROJECT_ROOT_DIRECTORY\models,
# which in the installed app is Spooky\_internal\models.
models_directory = repository_root_directory / "models"
if models_directory.is_dir():
    datas.append((str(models_directory), "models"))

analysis = Analysis(
    [str(repository_root_directory / "spooky" / "__main__.py")],
    pathex=[str(repository_root_directory)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hidden_imports,
    excludes=["tkinter", "pytest"],
    # LGPL-3.0: ship pynput as plain .py files that can be swapped, not inside the archive.
    module_collection_mode={"pynput": "py"},
    noarchive=False,
)

# Software OpenGL (20 MB): Spooky draws with QPainter and Qt Multimedia renders video
# through Direct3D, so the fallback for PCs without a graphics driver is never used.
analysis.binaries = [entry for entry in analysis.binaries if Path(entry[0]).name.lower() != "opengl32sw.dll"]

python_archive = PYZ(analysis.pure)

version_info = VSVersionInfo(
    ffi=FixedFileInfo(filevers=version_numbers, prodvers=version_numbers),
    kids=[
        StringFileInfo(
            [
                StringTable(
                    "040904B0",
                    [
                        StringStruct("CompanyName", "Spooky"),
                        StringStruct("FileDescription", "Spooky"),
                        StringStruct("FileVersion", app_version),
                        StringStruct("InternalName", "Spooky"),
                        StringStruct("OriginalFilename", "Spooky.exe"),
                        StringStruct("ProductName", "Spooky"),
                        StringStruct("ProductVersion", app_version),
                    ],
                )
            ]
        ),
        VarFileInfo([VarStruct("Translation", [1033, 1200])]),
    ],
)

spooky_executable = EXE(
    python_archive,
    analysis.scripts,
    [],
    exclude_binaries=True,
    name="Spooky",
    icon=str(build_directory / "spooky.ico"),
    version=version_info,
    # A tray app: no console window.
    console=False,
    upx=False,
)

COLLECT(
    spooky_executable,
    analysis.binaries,
    analysis.datas,
    name="Spooky",
    upx=False,
)
