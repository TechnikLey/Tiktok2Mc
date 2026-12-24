"""Tests for the raw actions REST endpoints."""

MINIMAL_ACTIONS = "# test actions\nfollow:/say hi\n"


class TestRawActionsUpdate:
    def test_invalid_content_returns_422_not_500(self, client):
        resp = client.put(
            "/api/v1/actions/raw",
            json={"content": "bad-trigger!:x\n"},
        )
        assert resp.status_code == 422
        assert "syntax errors" in resp.json()["detail"].lower()

    def test_valid_content_is_saved(self, client):
        resp = client.put(
            "/api/v1/actions/raw",
            json={"content": MINIMAL_ACTIONS},
        )
        assert resp.status_code == 200
        assert resp.json()["content"] == MINIMAL_ACTIONS


class TestGiftImageMap:
    def test_maps_webp_and_prefers_png(self, tmp_path, monkeypatch):
        from core.api.routes.actions import _build_gift_image_map

        pics = tmp_path / "pics"
        pics.mkdir()
        (pics / "New_Gift.webp").write_bytes(b"RIFF\x00\x00\x00\x00WEBP")
        (pics / "Rose.png").write_bytes(b"\x89PNG\r\n\x1a\n")
        (pics / "Rose.webp").write_bytes(b"RIFF\x00\x00\x00\x00WEBP")
        (pics / "ignored.txt").write_text("nope", encoding="utf-8")
        monkeypatch.setattr("core.paths.get_gift_pictures_dir", lambda: pics)

        assert _build_gift_image_map() == {
            "new gift": "/gifts-pictures/New_Gift.webp",
            "rose": "/gifts-pictures/Rose.png",
        }
