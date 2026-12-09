"""Platform hints for the Qt/pywebview entry points.

``gui.py`` and ``overlay.py`` are separate executables but share the same
pywebview startup requirements.  Keeping the Linux Qt6 install hint in one
place prevents the two entry points from drifting apart when distribution
packages change.
"""

from __future__ import annotations

import sys


def linux_install_hint() -> str:
    """Return distribution-specific Qt6 install instructions.

    Returns an empty string on every non-Linux platform so callers can append
    the hint unconditionally.  When ``/etc/os-release`` cannot be read a
    generic hint is returned instead of failing.
    """
    if sys.platform != "linux":
        return ""
    try:
        with open("/etc/os-release") as f:
            os_release = f.read()
    except FileNotFoundError:
        return "Install Qt6 system libraries for your distribution."
    if "Debian" in os_release or "Ubuntu" in os_release:
        return "sudo apt install libqt6webenginecore6 qt6-wayland libxcb-cursor0"
    if "Fedora" in os_release:
        return "sudo dnf install qt6-qtwebengine qt6-qtwayland libxcb-cursor"
    if "Arch" in os_release or "Manjaro" in os_release:
        return "sudo pacman -S qt6-webengine qt6-wayland"
    return "Install Qt6 system libraries for your distribution."
