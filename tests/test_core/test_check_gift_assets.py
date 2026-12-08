"""Tests for ``tools/check_gift_assets.py`` (gift catalogue/picture parity)."""

import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _load_tool():
    spec = importlib.util.spec_from_file_location(
        "check_gift_assets", ROOT / "tools" / "check_gift_assets.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _write_gifts(path: Path, names: list[str]) -> Path:
    path.write_text(
        json.dumps(
            [{"name": name, "id": i, "coins": 1} for i, name in enumerate(names)]
        ),
        encoding="utf-8",
    )
    return path


class TestCheckAssets:
    def test_reports_missing_and_orphaned(self, tmp_path):
        tool = _load_tool()
        gifts = _write_gifts(tmp_path / "gifts.json", ["Rose", "Ice Cream"])
        pictures = tmp_path / "pictures"
        pictures.mkdir()
        (pictures / "Rose.png").write_bytes(b"")
        (pictures / "Old_Gift.png").write_bytes(b"")

        report = tool.check_assets(gifts, pictures)

        assert report["gifts"] == 2
        assert report["pictures"] == 2
        assert report["missing"] == ["Ice Cream"]
        assert report["orphaned"] == ["Old_Gift"]
        assert report["duplicates"] == {}

    def test_duplicate_display_names_are_reported(self, tmp_path):
        tool = _load_tool()
        gifts = _write_gifts(tmp_path / "gifts.json", ["Blow Bubbles", "blow_bubbles!"])
        pictures = tmp_path / "pictures"
        pictures.mkdir()
        (pictures / "Blow_Bubbles.png").write_bytes(b"")

        report = tool.check_assets(gifts, pictures)

        assert report["missing"] == []
        assert report["orphaned"] == []
        assert report["duplicates"] == {"blow bubbles": 2}

    def test_normalisation_matches_api_route(self):
        tool = _load_tool()
        from core.api.routes.actions import _normalize_name

        for name in ["Rose", "Ice_Cream", "  Hello, World! ", "TikTok Universe"]:
            assert tool._normalize_name(name) == _normalize_name(name)

    def test_strict_mode_fails_only_on_missing_pictures(self, tmp_path, capsys):
        tool = _load_tool()
        pictures = tmp_path / "pictures"
        pictures.mkdir()
        (pictures / "Rose.png").write_bytes(b"")

        missing = _write_gifts(tmp_path / "missing.json", ["Rose", "Ice Cream"])
        assert (
            tool.main(
                ["--gifts", str(missing), "--pictures", str(pictures), "--strict"]
            )
            == 1
        )

        duplicated = _write_gifts(
            tmp_path / "duplicated.json", ["Rose", "Rose", "Rose"]
        )
        assert (
            tool.main(
                ["--gifts", str(duplicated), "--pictures", str(pictures), "--strict"]
            )
            == 0
        )
        capsys.readouterr()

    def test_invalid_catalogue_returns_error(self, tmp_path, capsys):
        tool = _load_tool()
        bad = tmp_path / "gifts.json"
        bad.write_text('{"not": "a list"}', encoding="utf-8")
        pictures = tmp_path / "pictures"
        pictures.mkdir()

        assert tool.main(["--gifts", str(bad), "--pictures", str(pictures)]) == 2
        assert "must contain a JSON list" in capsys.readouterr().err
