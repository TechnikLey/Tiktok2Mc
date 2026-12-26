"""Tests for the GUI installer build process.

These tests verify the NSIS script structure and the build.py
installer integration without requiring the actual makensis compiler.
"""

import sys
from pathlib import Path

import pytest

# Directory where the installer script lives
INSTALLER_DIR = Path(__file__).resolve().parent.parent.parent / "installer"
NSIS_SCRIPT = INSTALLER_DIR / "install.nsi"
LINUX_SCRIPT = INSTALLER_DIR / "install_linux.sh"


class TestInstallerScript:
    """Verify the NSIS installer script structure."""

    def test_nsis_script_exists(self):
        assert NSIS_SCRIPT.exists(), f"NSIS script not found at {NSIS_SCRIPT}"

    def test_nsis_script_has_required_pages(self):
        content = NSIS_SCRIPT.read_text(encoding="utf-8")
        required = [
            "MUI_PAGE_WELCOME",
            "MUI_PAGE_LICENSE",
            "MUI_PAGE_DIRECTORY",
            "MUI_PAGE_COMPONENTS",
            "MUI_PAGE_INSTFILES",
            "MUI_PAGE_FINISH",
            "MUI_UNPAGE_CONFIRM",
            "MUI_UNPAGE_INSTFILES",
        ]
        for section in required:
            assert section in content, f"Missing NSIS page: {section}"

    def test_nsis_script_has_install_type_page(self):
        content = NSIS_SCRIPT.read_text(encoding="utf-8")
        assert "InstallTypeCreate" in content
        assert "InstallTypeLeave" in content
        assert "Basic Installation" in content
        assert "Advanced Installation" in content

    def test_nsis_script_has_advanced_pages(self):
        content = NSIS_SCRIPT.read_text(encoding="utf-8")
        assert "AdvancedComponentsCreate" in content
        assert "GuiModeCreate" in content
        assert "JavaPortCreate" in content
        assert "AutostartModeCreate" not in content

    def test_nsis_script_has_skip_logic_in_create_functions(self):
        content = NSIS_SCRIPT.read_text(encoding="utf-8")
        assert "SkipIfBasic" not in content
        assert "SkipIfAdvanced" not in content
        # Skip logic is inline: each advanced Create function checks InstallType
        assert "AdvancedComponentsCreate" in content
        assert "GuiModeCreate" in content
        assert "JavaPortCreate" in content

    def test_nsis_script_has_product_definitions(self):
        content = NSIS_SCRIPT.read_text(encoding="utf-8")
        assert '!define PRODUCT_NAME "TikTok2MC"' in content
        assert "PRODUCT_PUBLISHER" in content
        assert "PRODUCT_WEB_SITE" in content

    def test_nsis_script_has_install_sections(self):
        content = NSIS_SCRIPT.read_text(encoding="utf-8")
        assert 'Section "TikTok2MC" SEC_APP' in content
        assert 'Section "Desktop Shortcut" SEC_DESKTOP' in content
        assert 'Section "Start Menu Shortcut" SEC_STARTMENU' in content

    def test_nsis_script_has_uninstall_section(self):
        content = NSIS_SCRIPT.read_text(encoding="utf-8")
        assert 'Section "Uninstall"' in content
        assert "DeleteRegValue HKCU" in content
        assert 'DeleteRegKey HKCU "${PRODUCT_UNINSTALL_KEY}"' in content
        assert "DeleteRegKey HKLM" not in content

    def test_nsis_script_preserves_existing_config(self):
        content = NSIS_SCRIPT.read_text(encoding="utf-8")
        assert "config.yaml" in content
        assert "SetOverwrite off" in content
        assert 'File /nonfatal /r "..\\build\\release\\app-*"' in content
        assert 'File /nonfatal /r "..\\build\\release\\server"' in content
        assert 'File /x "TikTok2MC-Setup.exe" "..\\build\\release\\*.*"' in content

    def test_nsis_script_is_per_user_and_extractable_by_updater(self):
        content = NSIS_SCRIPT.read_text(encoding="utf-8")
        assert "RequestExecutionLevel user" in content
        assert "RequestExecutionLevel admin" not in content
        assert 'InstallDir "$LOCALAPPDATA\\Programs\\${PRODUCT_NAME}"' in content
        assert "SetShellVarContext current" in content
        assert 'ReadEnvStr $0 "T2M_EXTRACT_DIR"' in content
        assert "${If} $ExtractOnly == 1" in content
        assert "SetErrorLevel 0" in content
        assert "Quit" in content

    def test_nsis_script_has_gui_mode_conditional_shortcut(self):
        content = NSIS_SCRIPT.read_text(encoding="utf-8")
        assert "GuiDefaultMode" in content
        assert "CreateShortCut" in content
        # Desktop shortcut respects GUI mode
        assert "$INSTDIR\\core\\gui.exe" in content
        assert "$INSTDIR\\start.exe" in content

    def test_nsis_script_startup_page_for_both_modes(self):
        content = NSIS_SCRIPT.read_text(encoding="utf-8")
        assert "StartupPageCreate" in content
        assert "StartupPageLeave" in content
        # Startup page uses simple Page custom (no skip logic inside)
        assert "Page custom StartupPageCreate StartupPageLeave" in content
        # Autostart respects GUI mode in Advanced
        assert "GuiDefaultMode" in content


class TestLinuxInstallerScript:
    """Verify the Linux shell installer script structure."""

    def test_linux_script_exists(self):
        assert LINUX_SCRIPT.exists(), f"Linux script not found at {LINUX_SCRIPT}"

    def test_linux_script_has_install_type_selection(self):
        content = LINUX_SCRIPT.read_text(encoding="utf-8")
        assert "Basic Installation" in content
        assert "Advanced Installation" in content
        assert "INSTALL_TYPE" in content

    def test_linux_script_has_advanced_options(self):
        content = LINUX_SCRIPT.read_text(encoding="utf-8")
        assert "GUI_MODE" in content
        assert "JAVA_PATH" in content
        assert "API_PORT" in content
        assert "AUTOSTART_ENABLED" in content
        assert "AUTOSTART_MODE" not in content

    def test_linux_script_has_component_selection(self):
        content = LINUX_SCRIPT.read_text(encoding="utf-8")
        assert "INSTALL_PLUGINS" in content
        assert "INSTALL_MC_SERVER" in content
        assert "INSTALL_DOCS" in content

    def test_linux_script_has_desktop_entries(self):
        content = LINUX_SCRIPT.read_text(encoding="utf-8")
        # Installer is per-user (no root) -> desktop entries live under ~/.local/share/applications
        assert 'DESKTOP_DIR="$DATA_HOME/applications"' in content
        assert "$DESKTOP_DIR/tiktok2mc.desktop" in content
        assert "$DESKTOP_DIR/tiktok2mc-fullsystem.desktop" in content

    def test_linux_script_has_archive_marker(self):
        content = LINUX_SCRIPT.read_text(encoding="utf-8")
        assert "__ARCHIVE_BELOW__" in content


class TestBuildPyInstallerIntegration:
    """Verify build.py exposes a dedicated installer build command."""

    def test_build_py_has_no_removed_installer_flag(self):
        content = (INSTALLER_DIR.parent / "build.py").read_text(encoding="utf-8")
        assert '"--installer"' not in content
        assert "BUILD_INSTALLER" not in content

    def test_build_py_has_installer_command(self):
        content = (INSTALLER_DIR.parent / "build.py").read_text(encoding="utf-8")
        assert 'sub.add_parser(\n        "installer"' in content
        assert "def cmd_installer(" in content

    def test_build_py_invokes_makensis_on_windows(self):
        content = (INSTALLER_DIR.parent / "build.py").read_text(encoding="utf-8")
        assert "makensis" in content
        assert "-DPRODUCT_VERSION=" in content
        assert "-DOUT_FILE=" in content
        assert 'script_dir / "installer" / "install.nsi"' in content

    def test_build_py_fails_when_makensis_missing(self):
        content = (INSTALLER_DIR.parent / "build.py").read_text(encoding="utf-8")
        assert "makensis not found" in content
        assert "needed to build the Windows installer" in content

    def test_installer_output_path_is_versionless(self):
        content = (INSTALLER_DIR.parent / "build.py").read_text(encoding="utf-8")
        assert '"TikTok2MC-Setup.exe"' in content
        assert "TikTok2Mc-Linux-Setup.sh" in content


class TestInstallerPrerequisites:
    """Check that all files referenced by the installer exist."""

    def test_license_file_exists(self):
        license_file = NSIS_SCRIPT.parent.parent / "LICENSE"
        assert license_file.exists(), "LICENSE file referenced by installer not found"

    def test_nsis_references_build_release_directory(self):
        content = NSIS_SCRIPT.read_text(encoding="utf-8")
        assert 'File /r "..\\build\\release\\*"' in content

    @pytest.mark.skipif(
        sys.platform != "win32",
        reason="Requires a built build/release dir (not present in CI test job)",
    )
    def test_build_release_directory_exists_or_can_be_created(self):
        build_dir = NSIS_SCRIPT.parent.parent / "build" / "release"
        assert build_dir.parent.exists()

    def test_linux_script_references_archive_marker(self):
        content = LINUX_SCRIPT.read_text(encoding="utf-8")
        assert "__ARCHIVE_BELOW__" in content
