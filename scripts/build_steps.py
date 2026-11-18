"""
Steps of the installer build that are easier in Python than in PowerShell.
scripts/build_installer.ps1 runs each one with the build venv's Python:

  bake-settings <release.env> <build_settings.json>
      The public settings the installed app runs with (the worker URL and the like).
      Refuses anything that is not on the list below, so an API key can never be baked in.
  generate-com-wrappers
      Writes comtypes' Python wrappers for UI Automation and the SAPI voice into the build
      venv, so PyInstaller bundles them instead of the app generating them into %TEMP%.
  make-icon <spooky.ico>
      Spooky's blue triangle as a multi-size .ico for Spooky.exe and the installer.
  check-no-keys <bundle folder> [<developer .env>]
      Fails if the bundle holds a .env file or any API key value from the developer's .env.
  collect-licenses <output folder>
      Licence notices for everything bundled: Python, every package in the build venv, Qt.
"""

import importlib.metadata
import json
import struct
import sys
from pathlib import Path

REPOSITORY_ROOT_DIRECTORY = Path(__file__).resolve().parent.parent

# Only public settings: anyone can read them out of the installed files. The API keys
# live on the worker (worker/), never in the app. SPOOKY_WORKER_APP_SECRET only keeps
# casual strangers off the worker; it is not a real secret once shipped.
BAKEABLE_SETTING_NAMES = (
    "SPOOKY_WORKER_URL",
    "SPOOKY_WORKER_APP_SECRET",
    "SPOOKY_ONBOARDING_VIDEO_URL",
    "SPOOKY_EMAIL_SIGNUP_URL",
    "SPOOKY_FEEDBACK_URL",
    "SPOOKY_SUPPORT_EMAIL",
    "SPOOKY_WAKE_WORD_MODEL_URL",
)

# Installed in the build venv to build Spooky, but not shipped inside it.
BUILD_ONLY_DISTRIBUTION_NAMES = {
    "pyinstaller",
    "pyinstaller-hooks-contrib",
    "altgraph",
    "pefile",
    "pywin32-ctypes",
    "pip",
    "setuptools",
    "wheel",
}


class BuildStepError(Exception):
    pass


def bake_settings(release_settings_path: Path, build_settings_path: Path) -> None:
    from dotenv import dotenv_values

    if not release_settings_path.is_file():
        raise BuildStepError(
            f"{release_settings_path} not found. Copy release.env.example to release.env and set SPOOKY_WORKER_URL."
        )
    release_settings = dotenv_values(release_settings_path)
    unknown_setting_names = [name for name in release_settings if name not in BAKEABLE_SETTING_NAMES]
    if unknown_setting_names:
        raise BuildStepError(
            f"{release_settings_path.name} may only hold {', '.join(BAKEABLE_SETTING_NAMES)}. "
            f"Remove {', '.join(unknown_setting_names)}: API keys belong on the worker, not in the app."
        )
    worker_url = (release_settings.get("SPOOKY_WORKER_URL") or "").strip()
    if not worker_url.startswith(("https://", "http://")):
        raise BuildStepError(f"Set SPOOKY_WORKER_URL in {release_settings_path.name} to the deployed worker's address.")

    # An empty value is kept on purpose: SPOOKY_ONBOARDING_VIDEO_URL= turns the video off.
    baked_settings = {name: (value or "").strip() for name, value in release_settings.items()}
    build_settings_path.parent.mkdir(parents=True, exist_ok=True)
    build_settings_path.write_text(json.dumps(baked_settings, indent=2), "utf-8")
    print(f"Baked {', '.join(baked_settings)} into {build_settings_path}")


def generate_com_wrappers() -> None:
    import comtypes.client

    # The same calls the app makes (screen/ui_automation_lookup.py, voice/system_speech_fallback.py).
    comtypes.client.GetModule("UIAutomationCore.dll")
    comtypes.client.CreateObject("SAPI.SpVoice")
    print("Generated comtypes wrappers for UI Automation and the SAPI voice")


def draw_spooky_triangle_png(icon_size: int) -> bytes:
    from PySide6.QtCore import QBuffer, QIODevice, QPointF, Qt
    from PySide6.QtGui import QImage, QPainter, QPainterPath

    from spooky.ui.design_system import OVERLAY_CURSOR_BLUE

    icon_image = QImage(icon_size, icon_size, QImage.Format.Format_ARGB32)
    icon_image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(icon_image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    # Same shape as build_spooky_tray_icon in spooky/ui/tray_icon.py, which draws it in a 64 px box.
    painter.translate(icon_size / 2, icon_size / 2)
    painter.scale(icon_size / 64, icon_size / 64)
    painter.rotate(-35)
    triangle_path = QPainterPath(QPointF(0, -26))
    triangle_path.lineTo(22, 18)
    triangle_path.lineTo(-22, 18)
    triangle_path.closeSubpath()
    painter.fillPath(triangle_path, OVERLAY_CURSOR_BLUE)
    painter.end()

    png_buffer = QBuffer()
    png_buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    icon_image.save(png_buffer, "PNG")
    return bytes(png_buffer.data())


def make_icon(icon_path: Path) -> None:
    from PySide6.QtGui import QGuiApplication

    sys.path.insert(0, str(REPOSITORY_ROOT_DIRECTORY))
    # QPainter needs an application object; "offscreen" opens no window.
    application = QGuiApplication(["make-icon", "-platform", "offscreen"])  # noqa: F841 (kept alive while drawing)

    icon_sizes = (16, 20, 24, 32, 40, 48, 64, 128, 256)
    png_images = [draw_spooky_triangle_png(icon_size) for icon_size in icon_sizes]

    # .ico layout: a 6-byte header, one 16-byte entry per image, then the images.
    # Windows Vista and later read PNG-compressed images at every size.
    ico_header = struct.pack("<HHH", 0, 1, len(icon_sizes))
    directory_entries = b""
    image_offset = len(ico_header) + 16 * len(icon_sizes)
    for icon_size, png_image in zip(icon_sizes, png_images):
        size_in_entry = 0 if icon_size >= 256 else icon_size  # 0 means 256 in the format
        directory_entries += struct.pack(
            "<BBBBHHII", size_in_entry, size_in_entry, 0, 0, 1, 32, len(png_image), image_offset
        )
        image_offset += len(png_image)
    icon_path.parent.mkdir(parents=True, exist_ok=True)
    icon_path.write_bytes(ico_header + directory_entries + b"".join(png_images))
    print(f"Wrote {icon_path} ({', '.join(str(size) for size in icon_sizes)} px)")


def check_no_keys(bundle_directory: Path, developer_env_path: Path | None) -> None:
    from dotenv import dotenv_values

    bundled_env_files = [path for path in bundle_directory.rglob("*") if path.name.lower() == ".env"]
    if bundled_env_files:
        raise BuildStepError(f"A .env file ended up in the bundle: {bundled_env_files[0]}")

    key_values = []
    if developer_env_path and developer_env_path.is_file():
        key_values = [
            value.strip().encode("utf-8")
            for name, value in dotenv_values(developer_env_path).items()
            if name.endswith("_API_KEY") and value and len(value.strip()) >= 16
        ]
    for bundled_file_path in bundle_directory.rglob("*"):
        if not bundled_file_path.is_file():
            continue
        file_bytes = bundled_file_path.read_bytes()
        for key_value in key_values:
            if key_value in file_bytes:
                raise BuildStepError(f"An API key from {developer_env_path} is inside {bundled_file_path}")
    print(f"No .env file and none of {len(key_values)} API keys from the developer's .env in {bundle_directory}")


def _licence_text_files(distribution: importlib.metadata.Distribution) -> list[Path]:
    """Licence files the package ships in its .dist-info folder."""
    licence_name_starts = ("license", "licence", "copying", "notice", "authors")
    return sorted(
        Path(str(distribution.locate_file(recorded_path)))
        for recorded_path in distribution.files or []
        if recorded_path.parts[0].endswith(".dist-info") and recorded_path.name.lower().startswith(licence_name_starts)
    )


def _licence_description(metadata) -> str:
    if metadata.get("License-Expression"):
        return metadata["License-Expression"]
    licence_field = (metadata.get("License") or "").strip()
    # Some packages paste their whole licence text into this field; the text follows anyway.
    if licence_field and len(licence_field) < 100:
        return licence_field
    classifier_licences = [
        classifier.split("::")[-1].strip()
        for classifier in metadata.get_all("Classifier") or []
        if classifier.startswith("License ::")
    ]
    return ", ".join(classifier_licences) or "see the licence text below"


def collect_licenses(output_directory: Path) -> None:
    output_directory.mkdir(parents=True, exist_ok=True)
    (output_directory / "LICENSE-Spooky.txt").write_text(
        (REPOSITORY_ROOT_DIRECTORY / "LICENSE").read_text("utf-8"), "utf-8"
    )

    notice_sections = [
        "Third-party notices for Spooky\n"
        "==============================\n\n"
        "Spooky for Windows bundles the open-source components below. Each is listed with its\n"
        "version, licence and source, followed by its licence text.\n\n"
        "Qt and PySide6 (LGPL-3.0) are linked dynamically: their DLLs are separate files in the\n"
        "_internal\\PySide6 folder and can be replaced with your own build. pynput (LGPL-3.0) is\n"
        "shipped as its Python source in _internal\\pynput. The LGPL-3.0 and GPL-3.0 texts are in\n"
        "this folder. Qt source: https://download.qt.io/official_releases/qt/ and PySide6 source:\n"
        "https://download.qt.io/official_releases/QtForPython/. Qt Multimedia uses FFmpeg\n"
        "(LGPL-2.1-or-later, text in this folder; source https://ffmpeg.org/download.html).\n"
    ]

    python_licence_path = Path(sys.base_prefix) / "LICENSE.txt"
    notice_sections.append(
        f"Python {sys.version.split()[0]} (PSF License)\nhttps://www.python.org\n\n"
        + (python_licence_path.read_text("utf-8", errors="replace") if python_licence_path.is_file() else "")
    )

    bundled_distributions = sorted(
        (
            distribution
            for distribution in importlib.metadata.distributions()
            if distribution.metadata["Name"].lower() not in BUILD_ONLY_DISTRIBUTION_NAMES
        ),
        key=lambda distribution: distribution.metadata["Name"].lower(),
    )
    for distribution in bundled_distributions:
        metadata = distribution.metadata
        licence_description = _licence_description(metadata)
        project_address = metadata.get("Home-page") or next(
            (url.split(",", 1)[-1].strip() for url in metadata.get_all("Project-URL") or []), ""
        )
        section_text = f"{metadata['Name']} {metadata['Version']} ({licence_description})\n{project_address}\n"
        for licence_file_path in _licence_text_files(distribution):
            section_text += f"\n--- {licence_file_path.name} ---\n" + licence_file_path.read_text("utf-8", errors="replace")
        notice_sections.append(section_text)

    # livekit's native library carries its own notices (WebRTC and the Rust crates it is built from).
    try:
        import livekit.rtc

        livekit_notices_path = Path(livekit.rtc.__file__).parent / "resources" / "LICENSE.md"
        if livekit_notices_path.is_file():
            notice_sections.append(
                "livekit_ffi.dll (bundled with livekit): notices of the components it is built from\n\n"
                + livekit_notices_path.read_text("utf-8", errors="replace")
            )
    except ImportError:
        pass

    # Notices kept by hand (for example the offline "hey spooky" model, which is not a package).
    hand_kept_notices_path = REPOSITORY_ROOT_DIRECTORY / "docs" / "THIRD_PARTY_NOTICES.md"
    if hand_kept_notices_path.is_file():
        notice_sections.append(hand_kept_notices_path.read_text("utf-8"))

    separator = "\n\n" + "=" * 78 + "\n\n"
    (output_directory / "THIRD-PARTY-NOTICES.txt").write_text(separator.join(notice_sections), "utf-8")

    # Full texts the notices above refer to (LGPL-3.0 builds on GPL-3.0, so both are needed).
    for licence_text_path in sorted((REPOSITORY_ROOT_DIRECTORY / "scripts" / "licenses").glob("*.txt")):
        (output_directory / licence_text_path.name).write_text(licence_text_path.read_text("utf-8"), "utf-8")
    print(f"Wrote licence notices for {len(bundled_distributions)} packages to {output_directory}")


def main(arguments: list[str]) -> int:
    step_name, *step_arguments = arguments
    try:
        if step_name == "bake-settings":
            bake_settings(Path(step_arguments[0]), Path(step_arguments[1]))
        elif step_name == "generate-com-wrappers":
            generate_com_wrappers()
        elif step_name == "make-icon":
            make_icon(Path(step_arguments[0]))
        elif step_name == "check-no-keys":
            check_no_keys(Path(step_arguments[0]), Path(step_arguments[1]) if len(step_arguments) > 1 else None)
        elif step_name == "collect-licenses":
            collect_licenses(Path(step_arguments[0]))
        else:
            raise BuildStepError(f"Unknown build step {step_name!r}")
    except BuildStepError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
