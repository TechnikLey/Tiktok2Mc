from __future__ import annotations

from pathlib import Path


class TestBackupsList:
    def test_list_empty_when_no_backups(self, client):
        resp = client.get("/api/v1/backups")
        assert resp.status_code == 200
        body = resp.json()
        assert body["categories"] == []
        assert body["total"] == 0
        assert "backups" in body["root"]

    def test_list_shows_config_category_after_save(self, client, project_dir):
        _update_config(client, {"server_host": "0.0.0.1"})
        resp = client.get("/api/v1/backups")
        assert resp.status_code == 200
        cats = {c["category"]: c for c in resp.json()["categories"]}
        assert "config" in cats
        assert cats["config"]["count"] >= 1
        entry = cats["config"]["entries"][0]
        assert entry["filename"].startswith("config.v")
        assert entry["filename"].endswith(".yaml.bak")
        assert entry["label"]  # parsed timestamp
        assert entry["size"] > 0
        assert entry["restorable"] is True
        assert (project_dir / "data" / "backups" / "config").is_dir()

    def test_list_actions_category_after_save(self, client, project_dir):
        # First write creates the file; the second write creates the backup
        for _ in range(2):
            resp = client.put(
                "/api/v1/actions",
                json={
                    "triggers": [
                        {
                            "name": "follow",
                            "enabled": True,
                            "type": "Custom",
                            "commands": [{"type": "vanilla", "command": "say hi"}],
                        }
                    ]
                },
            )
            assert resp.status_code == 200
        resp = client.get("/api/v1/backups")
        cats = {c["category"] for c in resp.json()["categories"]}
        assert "actions" in cats

    def test_list_plugin_category(self, client, project_dir):
        plugin_cfg = project_dir / "src" / "plugins" / "testplugin" / "config.yaml"
        plugin_cfg.parent.mkdir(parents=True, exist_ok=True)
        plugin_cfg.write_text("enabled: true\n", encoding="utf-8")

        from core.backup import get_backup_manager

        get_backup_manager().create_backup(plugin_cfg, category="plugins/testplugin")

        resp = client.get("/api/v1/backups")
        assert resp.status_code == 200
        cats = {c["category"]: c for c in resp.json()["categories"]}
        assert "plugins/testplugin" in cats
        assert cats["plugins/testplugin"]["entries"][0]["restorable"] is True

    def test_list_marks_unknown_category_not_restorable(self, client, project_dir):
        from core.backup import get_backup_manager

        root = project_dir / "data"
        root.mkdir(exist_ok=True)
        source = root / "gifts.json"
        source.write_text("[]", encoding="utf-8")
        get_backup_manager().create_backup(source)  # -> category "_other"

        resp = client.get("/api/v1/backups")
        cats = {c["category"]: c for c in resp.json()["categories"]}
        assert "_other" in cats
        assert cats["_other"]["entries"][0]["restorable"] is False


class TestBackupsRestore:
    def test_restore_config_reverts_changes(self, client):
        current = client.get("/api/v1/config").json()["config"]
        original_host = current["server_host"]

        _update_config(client, {"server_host": "10.0.0.1"})
        assert (
            client.get("/api/v1/config").json()["config"]["server_host"] == "10.0.0.1"
        )

        backup = _newest_backup(client, "config")
        resp = client.post(
            "/api/v1/backups/restore",
            json={"category": "config", "filename": backup["filename"]},
        )
        assert resp.status_code == 200
        assert resp.json()["target"].endswith("config.yaml")

        restored = client.get("/api/v1/config").json()["config"]["server_host"]
        assert restored == original_host

    def test_restore_aborts_when_safety_snapshot_fails(self, client, monkeypatch):
        from types import SimpleNamespace

        from core.api.services import backups as backups_module
        from core.backup import get_backup_manager

        _update_config(client, {"server_host": "10.0.0.1"})
        backup = _newest_backup(client, "config")

        restore_calls = []

        def fail_snapshot(*_a, **_k):
            raise OSError("disk full")

        fake = SimpleNamespace(
            backup_root=get_backup_manager().backup_root,
            create_backup=fail_snapshot,
            restore_backup=lambda *a, **k: restore_calls.append((a, k)),
        )
        monkeypatch.setattr(backups_module, "get_backup_manager", lambda: fake)

        resp = client.post(
            "/api/v1/backups/restore",
            json={"category": "config", "filename": backup["filename"]},
        )

        assert resp.status_code == 500
        assert restore_calls == []
        assert (
            client.get("/api/v1/config").json()["config"]["server_host"] == "10.0.0.1"
        )

    def test_restore_unknown_category_400(self, client):
        resp = client.post(
            "/api/v1/backups/restore",
            json={"category": "nope", "filename": "x.bak"},
        )
        assert resp.status_code == 400

    def test_restore_traversal_filename_400(self, client):
        resp = client.post(
            "/api/v1/backups/restore",
            json={"category": "config", "filename": "../config.yaml"},
        )
        assert resp.status_code == 400

    def test_restore_category_traversal_400(self, client):
        resp = client.post(
            "/api/v1/backups/restore",
            json={"category": "../../evil", "filename": "x.bak"},
        )
        assert resp.status_code == 400

    def test_restore_custom_target_sibling_escape_400(self, client):
        # "../Tiktok2Mc-sibling/..." starts with the project root as a
        # string but resolves to a sibling directory — must be rejected.
        resp = client.post(
            "/api/v1/backups/restore",
            json={
                "category": "_other",
                "filename": "x.bak",
                "target": "../Tiktok2Mc-sibling/evil.yaml",
            },
        )
        assert resp.status_code == 400

    def test_restore_missing_file_400(self, client):
        resp = client.post(
            "/api/v1/backups/restore",
            json={
                "category": "config",
                "filename": "config.v20000101_000000_000000.yaml.bak",
            },
        )
        assert resp.status_code == 400

    def test_restore_other_with_custom_target(self, client, project_dir):
        from core.backup import get_backup_manager

        root = project_dir / "data"
        root.mkdir(exist_ok=True)
        source = root / "gifts.json"
        source.write_text("[]", encoding="utf-8")
        get_backup_manager().create_backup(source)

        target = project_dir / "data" / "restored_gifts.json"
        resp = client.post(
            "/api/v1/backups/restore",
            json={
                "category": "_other",
                "filename": source.name + ".bak",
                "target": "data/restored_gifts.json",
            },
        )
        # The filename may have a versioned name, so find it from the listing
        listed = client.get("/api/v1/backups").json()
        other_cat = next(
            (c for c in listed["categories"] if c["category"] == "_other"), None
        )
        assert other_cat is not None
        bak_name = other_cat["entries"][0]["filename"]
        resp = client.post(
            "/api/v1/backups/restore",
            json={
                "category": "_other",
                "filename": bak_name,
                "target": "data/restored_gifts.json",
            },
        )
        assert resp.status_code == 200
        assert resp.json()["target"].endswith("restored_gifts.json")
        assert target.exists()

    def test_restore_other_without_target_400(self, client, project_dir):
        from core.backup import get_backup_manager

        root = project_dir / "data"
        root.mkdir(exist_ok=True)
        source = root / "gifts.json"
        source.write_text("[]", encoding="utf-8")
        get_backup_manager().create_backup(source)

        listed = client.get("/api/v1/backups").json()
        other_cat = next(
            (c for c in listed["categories"] if c["category"] == "_other"), None
        )
        assert other_cat is not None
        bak_name = other_cat["entries"][0]["filename"]
        resp = client.post(
            "/api/v1/backups/restore",
            json={"category": "_other", "filename": bak_name},
        )
        assert resp.status_code == 400

    def test_restore_custom_target_escape_400(self, client, project_dir):
        from core.backup import get_backup_manager

        root = project_dir / "data"
        root.mkdir(exist_ok=True)
        source = root / "gifts.json"
        source.write_text("[]", encoding="utf-8")
        get_backup_manager().create_backup(source)

        listed = client.get("/api/v1/backups").json()
        other_cat = next(
            (c for c in listed["categories"] if c["category"] == "_other"), None
        )
        assert other_cat is not None
        bak_name = other_cat["entries"][0]["filename"]
        resp = client.post(
            "/api/v1/backups/restore",
            json={
                "category": "_other",
                "filename": bak_name,
                "target": "../../etc/passwd",
            },
        )
        assert resp.status_code == 400


class TestBackupsCreate:
    def test_create_config_and_actions(self, client, project_dir):
        (project_dir / "data" / "actions.mca").write_text(
            "# test\nfollow:/say hi\n", encoding="utf-8"
        )
        resp = client.post(
            "/api/v1/backups/create", json={"targets": ["config", "actions"]}
        )
        assert resp.status_code == 200
        body = resp.json()
        created = {c["target"] for c in body["created"]}
        assert "config" in created
        assert "actions" in created

        listed = client.get("/api/v1/backups").json()["categories"]
        cats = {c["category"] for c in listed}
        assert "config" in cats
        assert "actions" in cats

    def test_create_skips_unknown_target(self, client):
        resp = client.post("/api/v1/backups/create", json={"targets": ["wat"]})
        assert resp.status_code == 200
        assert resp.json()["created"] == []
        assert "wat" in resp.json()["skipped"]


class TestBackupsDiff:
    def test_diff_reports_changes(self, client):
        from core.backup import get_backup_manager

        manager = get_backup_manager()
        manager.coalesce_seconds = 0

        _update_config(client, {"server_host": "10.0.0.1"})
        _update_config(client, {"server_host": "10.0.0.2"})

        backup = _newest_backup(client, "config")
        resp = client.get(
            "/api/v1/backups/diff",
            params={"category": "config", "filename": backup["filename"]},
        )

        assert resp.status_code == 200
        body = resp.json()
        assert body["identical"] is False
        assert "server_host" in body["diff"]
        assert "10.0.0.1" in body["diff"]
        assert "10.0.0.2" in body["diff"]

    def test_diff_reports_identical_backup(self, client):
        from core.backup import get_backup_manager

        manager = get_backup_manager()
        manager.coalesce_seconds = 0

        _update_config(client, {"server_host": "10.0.0.5"})
        resp = client.post("/api/v1/backups/create", json={"targets": ["config"]})
        assert resp.status_code == 200
        created = resp.json()["created"]
        assert created, "expected a fresh config backup"

        filename = Path(created[0]["path"]).name
        diff = client.get(
            "/api/v1/backups/diff",
            params={"category": "config", "filename": filename},
        ).json()

        assert diff["identical"] is True
        assert diff["diff"] == ""

    def test_diff_redacts_webhook_tokens(self, client, project_dir):
        from core.backup import get_backup_manager

        manager = get_backup_manager()
        manager.coalesce_seconds = 0
        config_file = project_dir / "config.yaml"

        def write_webhook(token, host):
            config_file.write_text(
                f"server_host: {host}\n"
                f"webhook: https://discord.com/api/webhooks/123456/{token}\n",
                encoding="utf-8",
            )

        write_webhook("secret-token-one", "127.0.0.1")
        backup = manager.create_backup(config_file, category="config")
        assert backup is not None
        write_webhook("secret-token-two", "127.0.0.2")

        resp = client.get(
            "/api/v1/backups/diff",
            params={"category": "config", "filename": backup.name},
        )

        assert resp.status_code == 200
        text = resp.json()["diff"]
        assert "secret-token-one" not in text
        assert "secret-token-two" not in text
        assert "__REDACTED__" in text

    def test_diff_rejects_traversal(self, client):
        resp = client.get(
            "/api/v1/backups/diff",
            params={"category": "../config", "filename": "config.yaml.bak"},
        )
        assert resp.status_code == 400


class TestBackupsVerify:
    def test_verify_reports_ok(self, client, project_dir):
        _update_config(client, {"server_host": "10.0.0.9"})
        backup = _newest_backup(client, "config")

        resp = client.get(
            "/api/v1/backups/verify",
            params={"category": "config", "filename": backup["filename"]},
        )

        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "ok"
        assert body["checksum"] is True

    def test_verify_detects_corruption(self, client, project_dir):
        _update_config(client, {"server_host": "10.0.0.9"})
        backup = _newest_backup(client, "config")
        path = project_dir / "data" / "backups" / "config" / backup["filename"]
        path.write_bytes(b"corrupted")

        resp = client.get(
            "/api/v1/backups/verify",
            params={"category": "config", "filename": backup["filename"]},
        )

        assert resp.status_code == 200
        assert resp.json()["status"] == "mismatch"

    def test_verify_reports_legacy_backup_unverified(self, client, project_dir):
        _update_config(client, {"server_host": "10.0.0.9"})
        backup = _newest_backup(client, "config")
        path = project_dir / "data" / "backups" / "config" / backup["filename"]
        path.with_name(path.name + ".sha256").unlink()

        resp = client.get(
            "/api/v1/backups/verify",
            params={"category": "config", "filename": backup["filename"]},
        )

        assert resp.status_code == 200
        assert resp.json()["status"] == "unverified"


def _update_config(client, patch):
    current = client.get("/api/v1/config").json()
    cfg = current["config"].copy()
    cfg.update(patch)
    resp = client.put("/api/v1/config", json={"config": cfg, "backup": True})
    assert resp.status_code == 200
    return resp


def _newest_backup(client, category):
    resp = client.get("/api/v1/backups")
    assert resp.status_code == 200
    for c in resp.json()["categories"]:
        if c["category"] == category:
            assert c["entries"], f"no backups in category {category}"
            return c["entries"][0]
    raise AssertionError(f"category {category} not found")
