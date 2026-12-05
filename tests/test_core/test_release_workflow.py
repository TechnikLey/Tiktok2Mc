"""Tests for the CI release workflow (installer-only distribution).

Releases publish exactly two user-facing artifacts: the Windows NSIS
``.exe`` installer and the Linux self-extracting ``.sh`` installer (each
with a ``.sha256`` companion). Portable ZIP/TAR archives must not be
uploaded or published anymore.
"""

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "build.yml"
BUILD_PY = REPO_ROOT / "build.py"


class TestBuildWorkflowInstallerSteps:
    """Verify the workflow builds and publishes installers only."""

    def test_workflow_file_exists(self):
        assert WORKFLOW.exists(), f"build.yml not found at {WORKFLOW}"

    def test_build_does_not_pass_removed_installer_flag(self):
        content = WORKFLOW.read_text(encoding="utf-8")
        assert "python build.py app --installer" not in content
        assert "python build.py app" in content

    def test_build_receives_release_signing_key(self):
        """The embedded manifest must be signed with the production key."""
        content = WORKFLOW.read_text(encoding="utf-8")
        assert "Verify release signing key" in content
        assert (
            "T2M_SIGNING_PRIVATE_KEY: ${{ secrets.T2M_SIGNING_PRIVATE_KEY }}" in content
        )

    def test_windows_installer_uploaded(self):
        content = WORKFLOW.read_text(encoding="utf-8")
        assert "name: TikTok2Mc-Windows-Installer" in content
        assert "path: build/TikTok2MC-Setup.exe" in content
        assert "if: matrix.os == 'windows-latest'" in content

    def test_linux_installer_uploaded(self):
        content = WORKFLOW.read_text(encoding="utf-8")
        assert "name: TikTok2Mc-Linux-Installer" in content
        assert "path: build/TikTok2Mc-Linux-Setup.sh" in content
        assert "if: matrix.os == 'ubuntu-latest'" in content

    def test_release_downloads_both_installers(self):
        content = WORKFLOW.read_text(encoding="utf-8")
        assert "name: TikTok2Mc-Windows-Installer" in content
        assert "name: TikTok2Mc-Linux-Installer" in content
        assert "path: installer-win/" in content
        assert "path: installer-linux/" in content

    def test_release_files_are_installers_only(self):
        content = WORKFLOW.read_text(encoding="utf-8")
        windows = "TikTok2MC-${{ github.ref_name }}-Windows-Setup.exe"
        linux = "TikTok2Mc-${{ github.ref_name }}-Linux-Setup.sh"
        assert windows in content
        assert linux in content
        assert ".sha256" not in content
        assert "sha256sum" not in content

    def test_no_portable_archives_in_release(self):
        content = WORKFLOW.read_text(encoding="utf-8")
        assert "TikTok2Mc-Linux-Archive" not in content
        assert "TikTok2Mc-${{ github.ref_name }}-Windows.zip" not in content
        assert "TikTok2Mc-${{ github.ref_name }}-Linux.tar.gz" not in content
        assert "zip -9 -r" not in content
        assert "tar -czf" not in content


class TestBuildWaypointIntegrity:
    """Verify the Linux installer payload keeps symlinks intact.

    The self-extracting Linux installer embeds one tar.gz; the shared
    PyQt6 runtime must stay stored as links instead of being duplicated,
    so the installer remains small enough for a GitHub release asset.
    """

    def test_build_py_linux_installer_tar_includes_symlinks(self):
        content = BUILD_PY.read_text(encoding="utf-8")
        assert "entry.is_symlink()" in content
        assert 'tarfile.open(tar_path, "w:gz")' in content

    def test_build_py_uses_default_non_dereferencing_tarfile(self):
        content = BUILD_PY.read_text(encoding="utf-8")
        # tarfile.add() only follows symlinks when dereference=True is passed;
        # the installer tar must store them as links to stay small.
        assert "dereference=True" not in content
