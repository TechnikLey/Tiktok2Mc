"""Tests for core.gift_sync (TikTok gift catalog auto-sync)."""

from __future__ import annotations

import json
from unittest.mock import patch

import pytest
import requests

from core.gift_sync import (
    GiftSyncError,
    diff_catalogs,
    download_missing_gift_images,
    extract_image_urls,
    fetch_fallback_gifts,
    normalize_entries,
    normalize_gift_name,
    prune_unused_gift_images,
    read_catalog,
    sync_gifts,
    write_catalog,
)

WEBP_MAGIC = b"RIFF\x2a\x00\x00\x00WEBPVP8X" + b"\x00" * 16
PNG_MAGIC = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
ICON_URL = "https://p16-webcast.tiktokcdn.com/img/alisg/test.png~tplv-obj.webp"


def _image_response(content: bytes, content_type: str = "image/webp"):
    """Build a minimal ``requests.Response``-like object for icon downloads."""
    resp = type("R", (), {})()
    resp.content = content
    resp.headers = {"Content-Type": content_type}
    resp.raise_for_status = lambda: None
    return resp


class TestNormalizeEntries:
    def test_official_shape(self):
        raw = [
            {"id": 1, "name": "Rose", "diamond_count": 1},
            {"id": 2, "name": "Lion", "diamond_count": 1000},
        ]
        out = normalize_entries(raw)
        assert [(e["id"], e["name"], e["coins"]) for e in out] == [
            (1, "Rose", 1),
            (2, "Lion", 1000),
        ]

    def test_skips_bad_entries(self):
        raw = [
            {"id": "x", "name": "bad"},
            {"id": 1, "name": ""},
            {"id": 2, "name": "ok", "diamond_count": None},
        ]
        assert normalize_entries(raw) == [{"name": "ok", "coins": 0, "id": 2}]

    def test_dedupe_id_later_wins(self):
        raw = [
            {"id": 1, "name": "a", "diamond_count": 1},
            {"id": 1, "name": "b", "diamond_count": 2},
        ]
        assert normalize_entries(raw) == [{"name": "b", "coins": 2, "id": 1}]

    def test_fallback_coins_key(self):
        raw = [{"id": 3, "name": "x", "coins": 5}]
        assert normalize_entries(raw)[0]["coins"] == 5

    def test_sorted_deterministic(self):
        raw = [
            {"id": 1, "name": "b", "diamond_count": 5},
            {"id": 2, "name": "a", "diamond_count": 1},
        ]
        out = normalize_entries(raw)
        assert [e["coins"] for e in out] == [1, 5]


class TestDiffCatalogs:
    def test_added_removed_renamed(self):
        old = [{"id": 1, "name": "a"}, {"id": 2, "name": "b"}]
        new = [{"id": 1, "name": "a2"}, {"id": 3, "name": "c"}]
        assert diff_catalogs(old, new) == {"added": 1, "removed": 1, "renamed": 1}


class TestReadCatalog:
    def test_missing(self, tmp_path):
        assert read_catalog(tmp_path / "nope.json") == []

    def test_invalid(self, tmp_path):
        p = tmp_path / "x.json"
        p.write_text("{bad", encoding="utf-8")
        assert read_catalog(p) == []

    def test_valid(self, tmp_path):
        p = tmp_path / "x.json"
        p.write_text(json.dumps([{"id": 1, "name": "a", "coins": 1}]), encoding="utf-8")
        assert read_catalog(p) == [{"id": 1, "name": "a", "coins": 1}]


class TestWriteCatalog:
    def test_atomic(self, tmp_path):
        p = tmp_path / "sub" / "gifts.json"
        write_catalog(p, [{"id": 1, "name": "a", "coins": 1}])
        assert p.exists()
        assert json.loads(p.read_text(encoding="utf-8")) == [
            {"id": 1, "name": "a", "coins": 1}
        ]
        assert not list((tmp_path / "sub").glob(".*tmp"))

    def test_overwrites(self, tmp_path):
        p = tmp_path / "g.json"
        write_catalog(p, [{"id": 1, "name": "a", "coins": 1}])
        write_catalog(p, [{"id": 2, "name": "b", "coins": 2}])
        assert json.loads(p.read_text(encoding="utf-8")) == [
            {"id": 2, "name": "b", "coins": 2}
        ]


class TestFetchFallback:
    def test_top_level_list(self):
        resp = type("R", (), {})()
        resp.raise_for_status = lambda: None
        resp.json = lambda: [{"id": 1, "name": "Rose", "diamond_count": 1}]
        with patch("core.gift_sync.requests.get", return_value=resp):
            assert fetch_fallback_gifts() == [
                {"id": 1, "name": "Rose", "diamond_count": 1}
            ]

    def test_failure(self):
        resp = type("R", (), {})()
        resp.raise_for_status = lambda: None
        resp.json = lambda: {"data": {"gifts": []}}
        with (
            patch("core.gift_sync.requests.get", return_value=resp),
            pytest.raises(GiftSyncError),
        ):
            fetch_fallback_gifts()


class TestSyncGifts:
    def test_success_overwrites_and_backs_up(self, tmp_path):
        target = tmp_path / "core" / "gifts.json"
        target.parent.mkdir()
        target.write_text(
            json.dumps([{"id": 99, "name": "old", "coins": 1}]), encoding="utf-8"
        )

        raw = [
            {"id": 1, "name": "Rose", "diamond_count": 1},
            {"id": 2, "name": "Lion", "diamond_count": 1000},
        ]

        with (
            patch("core.gift_sync.fetch_official_gifts", return_value=raw),
            patch("core.gift_sync._backup_existing") as backup,
        ):
            summary = sync_gifts(target_file=target, source="official")

        assert summary["ok"] is True
        assert summary["total"] == 2
        assert summary["added"] == 2
        assert summary["removed"] == 1
        backup.assert_called_once()
        data = json.loads(target.read_text(encoding="utf-8"))
        assert [e["id"] for e in data] == [1, 2]

    def test_fallback_chain(self, tmp_path):
        target = tmp_path / "g.json"
        raw = [{"id": 1, "name": "Rose", "diamond_count": 1}]
        with (
            patch(
                "core.gift_sync.fetch_official_gifts", side_effect=GiftSyncError("boom")
            ),
            patch("core.gift_sync.fetch_fallback_gifts", return_value=raw),
        ):
            summary = sync_gifts(target_file=target, source="auto")
        assert summary["ok"] is True
        assert summary["source"] == "fallback"

    def test_all_fail(self, tmp_path):
        target = tmp_path / "g.json"
        with (
            patch(
                "core.gift_sync.fetch_official_gifts", side_effect=GiftSyncError("boom")
            ),
            patch(
                "core.gift_sync.fetch_fallback_gifts",
                side_effect=GiftSyncError("boom2"),
            ),
        ):
            summary = sync_gifts(target_file=target, source="auto")
        assert summary["ok"] is False
        assert "boom" in summary["error"]

    def test_empty_payload(self, tmp_path):
        target = tmp_path / "g.json"
        with patch("core.gift_sync.fetch_official_gifts", return_value=[]):
            summary = sync_gifts(target_file=target, source="official")
        assert summary["ok"] is False

    def test_unknown_source_no_fail(self, tmp_path):
        target = tmp_path / "g.json"
        with patch(
            "core.gift_sync.fetch_official_gifts",
            return_value=[{"id": 1, "name": "x", "diamond_count": 1}],
        ):
            summary = sync_gifts(target_file=target, source="official")
        assert summary["ok"] is True

    def test_sync_downloads_missing_images(self, tmp_path):
        target = tmp_path / "core" / "gifts.json"
        pics = tmp_path / "pics"
        pics.mkdir()
        (pics / "Rose.png").write_bytes(PNG_MAGIC)
        raw = [
            {
                "id": 1,
                "name": "Rose",
                "diamond_count": 1,
                "icon": {"url_list": [ICON_URL]},
            },
            {
                "id": 2,
                "name": "New_Gift!",
                "diamond_count": 10,
                "icon": {"url_list": [ICON_URL]},
            },
        ]
        with (
            patch("core.gift_sync.fetch_official_gifts", return_value=raw),
            patch(
                "core.gift_sync.requests.get", return_value=_image_response(WEBP_MAGIC)
            ),
            patch("core.paths.get_gift_pictures_dir", return_value=pics),
        ):
            summary = sync_gifts(target_file=target, source="official")

        assert summary["ok"] is True
        assert summary["images_downloaded"] == 1
        assert summary["images_failed"] == 0
        assert (pics / "Rose.png").read_bytes() == PNG_MAGIC
        assert (pics / "new gift.webp").read_bytes() == WEBP_MAGIC


class TestGiftImageDownloads:
    def test_normalize_name_matches_route(self):
        from core.api.routes.actions import _normalize_name

        for name in ("New_Gift!", "  ROSE  ", "50% Off", "2027!", "😀"):
            assert normalize_gift_name(name) == _normalize_name(name)

    def test_extract_image_urls_prefers_icon_and_blocks_other_hosts(self):
        entry = {
            "icon": {
                "url_list": [
                    "http://p16-webcast.tiktokcdn.com/a.webp",
                    "https://evil.example.com/a.webp",
                    ICON_URL,
                    ICON_URL,
                ]
            },
            "image": {
                "url_list": ["https://p19-webcast.tiktokcdn.com/b.png~tplv-obj.webp"]
            },
        }
        assert extract_image_urls(entry) == [
            ICON_URL,
            "https://p19-webcast.tiktokcdn.com/b.png~tplv-obj.webp",
        ]

    def test_downloads_webp_and_skips_existing(self, tmp_path):
        pics = tmp_path / "pics"
        pics.mkdir()
        (pics / "Rose.png").write_bytes(PNG_MAGIC)
        raw = [
            {"id": 1, "name": "Rose", "icon": {"url_list": [ICON_URL]}},
            {"id": 2, "name": "Lion!", "icon": {"url_list": [ICON_URL]}},
            {"id": 3, "name": "No Icon"},
        ]
        catalog = normalize_entries(
            [
                {"id": 1, "name": "Rose", "diamond_count": 1},
                {"id": 2, "name": "Lion!", "diamond_count": 5},
                {"id": 3, "name": "No Icon", "diamond_count": 2},
            ]
        )
        with patch(
            "core.gift_sync.requests.get", return_value=_image_response(WEBP_MAGIC)
        ):
            result = download_missing_gift_images(
                raw, catalog, pictures_dir=pics, workers=2
            )
        assert result == {"downloaded": 1, "skipped": 2, "failed": 0}
        assert (pics / "Rose.png").read_bytes() == PNG_MAGIC
        assert (pics / "lion.webp").read_bytes() == WEBP_MAGIC

    def test_download_failures_are_counted_not_raised(self, tmp_path):
        pics = tmp_path / "pics"
        raw = [
            {
                "id": 1,
                "name": "Broken",
                "icon": {"url_list": [ICON_URL]},
            }
        ]
        catalog = normalize_entries([{"id": 1, "name": "Broken", "diamond_count": 1}])

        def _raise(*_args, **_kwargs):
            raise requests.RequestException("network down")

        with patch("core.gift_sync.requests.get", side_effect=_raise):
            result = download_missing_gift_images(
                raw, catalog, pictures_dir=pics, workers=2
            )
        assert result == {"downloaded": 0, "skipped": 0, "failed": 1}
        assert not list(pics.iterdir())

    def test_non_image_content_is_rejected(self, tmp_path):
        pics = tmp_path / "pics"
        raw = [{"id": 1, "name": "Fake", "icon": {"url_list": [ICON_URL]}}]
        catalog = normalize_entries([{"id": 1, "name": "Fake", "diamond_count": 1}])
        with patch(
            "core.gift_sync.requests.get",
            return_value=_image_response(b"<html>error page</html>" * 10, "text/html"),
        ):
            result = download_missing_gift_images(
                raw, catalog, pictures_dir=pics, workers=1
            )
        assert result["failed"] == 1
        assert not list(pics.iterdir())

    def test_downloads_all_missing_without_cap_and_reports_progress(self, tmp_path):
        pics = tmp_path / "pics"
        raw = [
            {"id": i, "name": f"Gift {i}", "icon": {"url_list": [ICON_URL]}}
            for i in range(3)
        ]
        catalog = normalize_entries(
            [{"id": i, "name": f"Gift {i}", "diamond_count": i} for i in range(3)]
        )
        progress = []
        with patch(
            "core.gift_sync.requests.get", return_value=_image_response(WEBP_MAGIC)
        ):
            result = download_missing_gift_images(
                raw,
                catalog,
                pictures_dir=pics,
                workers=1,
                on_progress=lambda *a: progress.append(a),
            )
        assert result == {"downloaded": 3, "skipped": 0, "failed": 0}
        assert len(list(pics.iterdir())) == 3
        assert progress[-1] == (3, 0, 3)

    def test_sync_gifts_can_skip_image_download(self, tmp_path):
        target = tmp_path / "gifts.json"
        raw = [
            {
                "id": 1,
                "name": "Rose",
                "diamond_count": 1,
                "icon": {"url_list": [ICON_URL]},
            }
        ]
        with (
            patch("core.gift_sync.fetch_official_gifts", return_value=raw),
            patch("core.gift_sync.download_missing_gift_images") as dl,
            patch("core.gift_sync._backup_existing"),
        ):
            summary = sync_gifts(target_file=target, download_images=False)
        assert summary["ok"] is True
        assert summary["images_downloaded"] == 0
        assert summary["images_removed"] == 0
        dl.assert_not_called()

    def test_prunes_unused_gift_images(self, tmp_path):
        pics = tmp_path / "pics"
        pics.mkdir()
        (pics / "Rose.png").write_bytes(PNG_MAGIC)
        (pics / "old gift.webp").write_bytes(WEBP_MAGIC)
        (pics / "notes.txt").write_text("keep", encoding="utf-8")
        catalog = normalize_entries([{"id": 1, "name": "Rose", "diamond_count": 1}])
        result = prune_unused_gift_images(catalog, pictures_dir=pics)
        assert result["removed"] == 1
        assert (pics / "Rose.png").exists()
        assert not (pics / "old gift.webp").exists()
        assert (pics / "notes.txt").exists()

    def test_prune_skips_empty_catalog(self, tmp_path):
        pics = tmp_path / "pics"
        pics.mkdir()
        (pics / "Rose.png").write_bytes(PNG_MAGIC)
        result = prune_unused_gift_images([], pictures_dir=pics)
        assert result["removed"] == 0
        assert (pics / "Rose.png").exists()
