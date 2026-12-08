class TestConfigEndpoints:
    def test_get_config_returns_config(self, client):
        resp = client.get("/api/v1/config")
        assert resp.status_code == 200
        body = resp.json()
        assert "path" in body
        assert "config" in body
        assert body["config"]["config_version"] == "1.0"

    def test_get_config_path_matches_project(self, client, project_dir):
        resp = client.get("/api/v1/config")
        assert str(project_dir / "config.yaml") in resp.json()["path"]

    def test_update_config_persists_changes(self, client):
        current = client.get("/api/v1/config").json()
        original = current["config"]["server_host"]

        new_config = current["config"].copy()
        new_config["server_host"] = "0.0.0.0"
        resp = client.put(
            "/api/v1/config", json={"config": new_config, "backup": False}
        )
        assert resp.status_code == 200
        assert resp.json()["config"]["server_host"] == "0.0.0.0"

        reread = client.get("/api/v1/config").json()
        assert reread["config"]["server_host"] == "0.0.0.0"

        # Restore
        original_config = current["config"]
        original_config["server_host"] = original
        client.put("/api/v1/config", json={"config": original_config, "backup": False})

    def test_update_config_validates_schema(self, client):
        # Sending a type-violating update must still fail after merge
        resp = client.put(
            "/api/v1/config", json={"config": {"java": "not_a_dict"}, "backup": False}
        )
        assert resp.status_code == 500

    def test_update_config_removes_deleted_nested_keys(self, client):
        cfg = client.get("/api/v1/config").json()["config"]
        cfg.setdefault("tiktok", {})["_delete_me"] = "temporary"
        resp = client.put("/api/v1/config", json={"config": cfg, "backup": False})
        assert resp.status_code == 200
        assert (
            client.get("/api/v1/config").json()["config"]["tiktok"]["_delete_me"]
            == "temporary"
        )

        # Sending the full config without the key must remove it on disk.
        cfg["tiktok"].pop("_delete_me")
        resp = client.put("/api/v1/config", json={"config": cfg, "backup": False})
        assert resp.status_code == 200
        assert (
            "_delete_me" not in client.get("/api/v1/config").json()["config"]["tiktok"]
        )

    def test_write_config_creates_user_config_in_dev_fallback(
        self, tmp_path, monkeypatch
    ):
        import core.paths
        from core.api.services import ApiService

        user_cfg = tmp_path / "config.yaml"
        defaults_cfg = tmp_path / "defaults" / "config.yaml"
        defaults_cfg.parent.mkdir(parents=True)
        defaults_cfg.write_text('config_version: "1.0"\n', encoding="utf-8")

        monkeypatch.setattr(core.paths, "get_root_dir", lambda: tmp_path)
        monkeypatch.setattr(core.paths, "get_config_file", lambda: user_cfg)

        svc = ApiService()
        assert svc.config_path == defaults_cfg

        svc.write_config(
            {"config_version": "1.0", "server_host": "127.0.0.1"}, backup=False
        )

        assert svc.config_path == user_cfg
        assert user_cfg.is_file()
        assert "server_host" in user_cfg.read_text(encoding="utf-8")
        # The shipped template must never be modified by the write fallback.
        assert "server_host" not in defaults_cfg.read_text(encoding="utf-8")

    def test_update_config_upgrades_version_on_write(self, client):
        current = client.get("/api/v1/config").json()
        cfg = current["config"].copy()
        cfg["config_version"] = "0.7"
        resp = client.put("/api/v1/config", json={"config": cfg, "backup": False})
        assert resp.status_code == 200
        assert resp.json()["config"]["config_version"] == "1.2"

    def test_update_config_backup_default_is_true(self, client):
        current = client.get("/api/v1/config").json()
        cfg = current["config"].copy()
        resp = client.put("/api/v1/config", json={"config": cfg})
        assert resp.status_code == 200

    def test_update_config_rejects_non_dict(self, client):
        resp = client.put(
            "/api/v1/config", json={"config": "not_a_dict", "backup": False}
        )
        assert resp.status_code == 422

    def test_get_config_file_not_found_404(self, client, project_dir):
        config_file = project_dir / "config.yaml"
        backup_path = config_file.with_name("config.yaml.test_bak")
        config_file.rename(backup_path)
        try:
            resp = client.get("/api/v1/config")
            assert resp.status_code == 404
        finally:
            backup_path.rename(config_file)

    def test_get_config_corrupt_500(self, client, project_dir):
        from core.yaml_utils import save_yaml

        config_file = project_dir / "config.yaml"
        config_file.write_text(": broken yaml [", encoding="utf-8")
        try:
            resp = client.get("/api/v1/config")
            assert resp.status_code == 500
        finally:
            from tests.conftest import MINIMAL_CONFIG

            save_yaml(config_file, MINIMAL_CONFIG, backup=False)


class TestConfigSecretRedaction:
    def _set_password(self, client, password):
        current = client.get("/api/v1/config").json()
        cfg = current["config"]
        cfg.setdefault("rcon", {})["password"] = password
        resp = client.put("/api/v1/config", json={"config": cfg, "backup": False})
        assert resp.status_code == 200

    def test_get_config_redacts_secrets(self, client):
        self._set_password(client, "super-secret")
        body = client.get("/api/v1/config").json()
        assert body["config"]["rcon"]["password"] == "__REDACTED__"

    def test_round_trip_preserves_secret(self, client):
        self._set_password(client, "super-secret")

        # GUI flow: read (redacted) → echo back unchanged
        redacted = client.get("/api/v1/config").json()["config"]
        resp = client.put("/api/v1/config", json={"config": redacted, "backup": False})
        assert resp.status_code == 200

        # The real value must still be on disk
        from core.api.services import ApiService

        stored = ApiService().read_config()
        assert stored["rcon"]["password"] == "super-secret"

    def test_secret_can_be_overwritten_with_new_value(self, client):
        self._set_password(client, "super-secret")
        current = client.get("/api/v1/config").json()
        cfg = current["config"]
        cfg["rcon"]["password"] = "new-secret"
        client.put("/api/v1/config", json={"config": cfg, "backup": False})

        from core.api.services import ApiService

        assert ApiService().read_config()["rcon"]["password"] == "new-secret"

    def test_empty_secret_stays_empty(self, client):
        self._set_password(client, "")
        body = client.get("/api/v1/config").json()
        assert body["config"]["rcon"]["password"] == ""


class TestUrlRedaction:
    def test_masks_discord_webhook_token(self):
        from core.api.services import _redact

        config = {
            "outbound": {
                "channels": [
                    {
                        "url": (
                            "https://discord.com/api/webhooks/123456/"
                            "abcdef-secret-token"
                        )
                    }
                ]
            }
        }
        redacted = _redact(config)
        url = redacted["outbound"]["channels"][0]["url"]
        assert "abcdef-secret-token" not in url
        assert "/webhooks/123456/" in url

    def test_masks_url_userinfo_and_query_token(self):
        from core.api.services import _redact

        redacted = _redact(
            {"callback_url": "https://user:pass@example.com/hook?token=abc&x=1"}
        )
        url = redacted["callback_url"]
        assert "user:pass" not in url
        assert "token=abc" not in url
        assert "x=1" in url

    def test_keeps_plain_url_unchanged(self):
        from core.api.services import _redact

        url = "https://example.com/path?a=1"
        assert _redact({"url": url})["url"] == url

    def test_redacted_url_placeholder_is_not_written_back(self):
        from core.api.services import REDACTED_PLACEHOLDER, _strip_redacted

        stripped = _strip_redacted(
            {"outbound": {"enabled": True, "url": REDACTED_PLACEHOLDER}}
        )
        assert stripped == {"outbound": {"enabled": True}}
