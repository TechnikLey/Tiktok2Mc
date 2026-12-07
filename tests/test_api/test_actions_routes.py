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
