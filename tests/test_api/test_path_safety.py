"""Tests for safe path-segment validation used by plugin/instance endpoints."""

import pytest

from core.api.path_safety import (
    UnsafePathNameError,
    resolve_under,
    validate_path_segment,
)


class TestValidatePathSegment:
    @pytest.mark.parametrize(
        "value", ["default", "my-plugin", "Plugin_1.2", "A" * 64, "0abc"]
    )
    def test_accepts_safe_names(self, value):
        assert validate_path_segment(value) == value

    @pytest.mark.parametrize(
        "value",
        [
            "",
            ".",
            "..",
            "../evil",
            "a/b",
            r"a\b",
            "a..b",
            "C:evil",
            " leading",
            "trailing ",
            "A" * 65,
            None,
            42,
        ],
    )
    def test_rejects_unsafe_names(self, value):
        with pytest.raises(UnsafePathNameError):
            validate_path_segment(value, kind="instance id")


class TestResolveUnder:
    def test_resolves_child(self, tmp_path):
        base = tmp_path / "base"
        base.mkdir()
        assert resolve_under(base, "child") == (base / "child").resolve()

    def test_rejects_escape(self, tmp_path):
        base = tmp_path / "base"
        base.mkdir()
        with pytest.raises(UnsafePathNameError, match="escapes"):
            resolve_under(base, "..", "outside")
