#!/usr/bin/env python3
"""Build script for packaging Sesame Studio as a Debian/Ubuntu .deb (amd64).

Usage:
    python build_linux_deb.py              # PyInstaller build + .deb
    python build_linux_deb.py --skip-build # repackage an existing dist/sesame-studio

Produces dist/sesame-studio_<version>_amd64.deb, which installs:
    /opt/sesame-studio/                          the PyInstaller one-dir bundle
    /usr/bin/sesame-studio                       symlink to the launcher
    /usr/share/applications/sesame-studio.desktop
    /usr/share/icons/hicolor/<size>/apps/sesame-studio.png
    /usr/share/doc/sesame-studio/copyright

Requires dpkg-deb (Debian/Ubuntu) and runs on Linux only.
"""

import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

PACKAGE = "sesame-studio"
ICON_SIZES = (48, 64, 128, 256, 512)

# PyInstaller bundles almost every shared library from the build host, but
# deliberately leaves the GL/EGL/xcb/Wayland stack to the target system (it
# must match the local GPU driver and display server). These are what the
# bundle resolves from outside itself; libxcb-cursor0 in particular is missing
# from many default installs and Qt's xcb platform plugin will not load
# without it. libc6 is added at build time from the build host's glibc.
DEPENDS = [
    "libgl1",
    "libegl1",
    "libxcb1",
    "libxcb-cursor0",
    "libfontconfig1",
]
# Only Qt's Wayland platform plugin needs these; without them Qt uses X11.
RECOMMENDS = [
    "libwayland-client0",
    "libwayland-cursor0",
    "libwayland-egl1",
]


def host_glibc_version() -> str:
    """glibc of the build host: the bundled libraries need at least this."""
    name, _, version = (os.confstr("CS_GNU_LIBC_VERSION") or "").partition(" ")
    if name != "glibc" or not version:
        sys.exit("ERROR: could not determine the build host's glibc version")
    return version


DESKTOP_ENTRY = """\
[Desktop Entry]
Type=Application
Name=Sesame Studio
GenericName=Robot Animation Studio
Comment=Pose, animate and design OLED faces for the Sesame robot
Exec=sesame-studio %f
Icon=sesame-studio
Terminal=false
Categories=Graphics;3DGraphics;
Keywords=robot;animation;servo;OLED;firmware;sesame;
StartupWMClass=sesame-studio
"""


def compute_sha256(filepath: Path) -> str:
    h = hashlib.sha256()
    with open(filepath, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def read_version(repo_root: Path) -> str:
    """Read __version__ from app/__init__.py without importing the app (and Qt)."""
    text = (repo_root / "app" / "__init__.py").read_text(encoding="utf-8")
    match = re.search(r'^__version__\s*=\s*["\']([^"\']+)["\']', text, re.M)
    if not match:
        sys.exit("ERROR: could not find __version__ in app/__init__.py")
    return match.group(1)


def run_pyinstaller(repo_root: Path) -> None:
    cmd = [sys.executable, "-m", "PyInstaller", "--clean", "--noconfirm",
           str(repo_root / "SesameStudio.spec")]
    print(f"Running: {' '.join(cmd)}")
    result = subprocess.run(cmd, cwd=str(repo_root))
    if result.returncode != 0:
        sys.exit(f"ERROR: PyInstaller failed with exit code {result.returncode}")


def write_icons(src_png: Path, icons_root: Path) -> None:
    from PIL import Image

    with Image.open(src_png) as img:
        img = img.convert("RGBA")
        for size in ICON_SIZES:
            out = icons_root / f"{size}x{size}" / "apps" / f"{PACKAGE}.png"
            out.parent.mkdir(parents=True, exist_ok=True)
            img.resize((size, size), Image.LANCZOS).save(out, optimize=True)


def normalize_permissions(root: Path) -> None:
    """Debian policy: directories 0755, files 0644 unless executable (0755)."""
    for dirpath, dirnames, filenames in os.walk(root):
        os.chmod(dirpath, 0o755)
        for name in filenames:
            path = Path(dirpath) / name
            if path.is_symlink():
                continue
            mode = path.stat().st_mode
            os.chmod(path, 0o755 if mode & 0o111 else 0o644)


def installed_size_kib(root: Path) -> int:
    total = 0
    for dirpath, _dirnames, filenames in os.walk(root):
        for name in filenames:
            path = Path(dirpath) / name
            if not path.is_symlink():
                total += path.stat().st_size
    return (total + 1023) // 1024


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--skip-build", action="store_true",
                        help="reuse an existing dist/sesame-studio bundle")
    args = parser.parse_args()

    if not sys.platform.startswith("linux"):
        sys.exit("ERROR: the .deb must be built on Linux")
    if shutil.which("dpkg-deb") is None:
        sys.exit("ERROR: dpkg-deb not found (install the 'dpkg' package)")

    repo_root = Path(__file__).resolve().parent
    dist_dir = repo_root / "dist"
    bundle_dir = dist_dir / PACKAGE
    version = read_version(repo_root)

    print("=" * 60)
    print(f"Building Sesame Studio {version} Debian package")
    print("=" * 60)

    if not args.skip_build:
        run_pyinstaller(repo_root)
    launcher = bundle_dir / PACKAGE
    if not launcher.exists():
        sys.exit(f"ERROR: expected launcher not found at {launcher}")

    stage = repo_root / "build" / "deb" / f"{PACKAGE}_{version}_amd64"
    if stage.exists():
        shutil.rmtree(stage)

    # Application bundle and launcher symlink
    shutil.copytree(bundle_dir, stage / "opt" / PACKAGE, symlinks=True)
    bin_dir = stage / "usr" / "bin"
    bin_dir.mkdir(parents=True)
    (bin_dir / PACKAGE).symlink_to(f"/opt/{PACKAGE}/{PACKAGE}")

    # Desktop integration
    share = stage / "usr" / "share"
    apps_dir = share / "applications"
    apps_dir.mkdir(parents=True)
    (apps_dir / f"{PACKAGE}.desktop").write_text(DESKTOP_ENTRY, encoding="utf-8")
    write_icons(repo_root / "assets" / "sesame-sticker2.png", share / "icons" / "hicolor")

    doc_dir = share / "doc" / PACKAGE
    doc_dir.mkdir(parents=True)
    shutil.copyfile(repo_root / "LICENSE", doc_dir / "copyright")

    normalize_permissions(stage)

    # Control file
    debian_dir = stage / "DEBIAN"
    debian_dir.mkdir()
    control = "\n".join([
        f"Package: {PACKAGE}",
        f"Version: {version}",
        "Section: devel",
        "Priority: optional",
        "Architecture: amd64",
        f"Installed-Size: {installed_size_kib(stage)}",
        f"Depends: libc6 (>= {host_glibc_version()}), {', '.join(DEPENDS)}",
        f"Recommends: {', '.join(RECOMMENDS)}",
        "Maintainer: dorianborian <dorianborian@users.noreply.github.com>",
        "Homepage: https://github.com/dorianborian/sesame-studio",
        "Description: Animation, pose sequencing and OLED face studio for the Sesame robot",
        " Sesame Studio poses a CAD-exact 3D model of the Sesame robot, sequences",
        " servo animations on a timeline with a physics preview, edits 128x64 OLED",
        " faces in face-bitmaps.h, and exports motion code for the Sesame firmware.",
        "",
    ])
    (debian_dir / "control").write_text(control, encoding="utf-8")
    os.chmod(debian_dir, 0o755)
    os.chmod(debian_dir / "control", 0o644)

    deb_path = dist_dir / f"{PACKAGE}_{version}_amd64.deb"
    cmd = ["dpkg-deb", "--root-owner-group", "-Zxz", "--build", str(stage), str(deb_path)]
    print(f"Running: {' '.join(cmd)}")
    result = subprocess.run(cmd)
    if result.returncode != 0:
        sys.exit(f"ERROR: dpkg-deb failed with exit code {result.returncode}")

    print("\n" + "=" * 60)
    print("Build Succeeded!")
    print(f"Package:    {deb_path}")
    print(f"Size:       {deb_path.stat().st_size / (1024 * 1024):.2f} MB")
    print(f"SHA-256:    {compute_sha256(deb_path)}")
    print(f"Install:    sudo apt install ./{deb_path.name}")
    print("=" * 60)


if __name__ == "__main__":
    main()
