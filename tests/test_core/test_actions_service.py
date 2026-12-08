"""Tests for the ActionsService parser and serializer."""

from core.api.services.actions import ActionsService, _detect_prefix, _strip_prefix


class TestDetectPrefix:
    def test_vanilla(self):
        assert _detect_prefix("/say hi") == ("vanilla", {})

    def test_rcon(self):
        assert _detect_prefix("!cmd") == ("rcon", {})

    def test_script(self):
        assert _detect_prefix("$script") == ("script", {})

    def test_overlay(self):
        assert _detect_prefix(">>text") == ("overlay", {})

    def test_named_overlay(self):
        assert _detect_prefix("@name>>text") == (
            "named_overlay",
            {"overlay_name": "name"},
        )

    def test_shell(self):
        assert _detect_prefix("&curl http://localhost") == ("shell", {})


class TestStripPrefix:
    def test_shell(self):
        assert (
            _strip_prefix("&curl http://localhost", "shell", {})
            == "curl http://localhost"
        )


class TestParse:
    def test_parses_shell_command(self):
        svc = ActionsService()
        triggers = svc.parse(text="12345:&curl http://localhost:29191/add")
        assert len(triggers) == 1
        assert triggers[0]["commands"][0]["type"] == "shell"
        assert (
            triggers[0]["commands"][0]["command"] == "curl http://localhost:29191/add"
        )

    def test_parses_shell_multiplier(self):
        svc = ActionsService()
        triggers = svc.parse(text="12345:&echo hi x3")
        assert triggers[0]["commands"][0]["type"] == "shell"
        assert triggers[0]["commands"][0]["command"] == "echo hi"
        assert triggers[0]["commands"][0]["multiplier"] == 3

    def test_parses_chained_shell_commands(self):
        svc = ActionsService()
        triggers = svc.parse(text="12345:&echo hello ; &echo world")
        assert len(triggers[0]["commands"]) == 2
        assert triggers[0]["commands"][0]["type"] == "shell"
        assert triggers[0]["commands"][0]["command"] == "echo hello"
        assert triggers[0]["commands"][1]["command"] == "echo world"


class TestValidateTriggers:
    def test_duplicate_enabled_triggers_returns_error(self):
        svc = ActionsService()
        triggers = [
            {"name": "like_2", "enabled": True, "type": "Event", "commands": []},
            {"name": "like_2", "enabled": True, "type": "Event", "commands": []},
        ]
        diags = svc.validate_triggers(triggers)
        assert any(d["code"] == "DUPLICATE_TRIGGER" for d in diags)

    def test_duplicate_disabled_trigger_allowed(self):
        svc = ActionsService()
        triggers = [
            {"name": "like_2", "enabled": True, "type": "Event", "commands": []},
            {"name": "like_2", "enabled": False, "type": "Event", "commands": []},
        ]
        diags = svc.validate_triggers(triggers)
        assert not any(d["code"] == "DUPLICATE_TRIGGER" for d in diags)

    def test_case_insensitive_duplicate_detection(self):
        svc = ActionsService()
        triggers = [
            {"name": "like_2", "enabled": True, "type": "Event", "commands": []},
            {"name": "LIKE_2", "enabled": True, "type": "Event", "commands": []},
        ]
        diags = svc.validate_triggers(triggers)
        assert any(d["code"] == "DUPLICATE_TRIGGER" for d in diags)

    def test_different_names_allowed(self):
        svc = ActionsService()
        triggers = [
            {"name": "like_2", "enabled": True, "type": "Event", "commands": []},
            {"name": "like_3", "enabled": True, "type": "Event", "commands": []},
        ]
        diags = svc.validate_triggers(triggers)
        assert not any(d["code"] == "DUPLICATE_TRIGGER" for d in diags)

    def test_serializes_shell_command(self):
        svc = ActionsService()
        raw = svc.serialize(
            [
                {
                    "name": "12345",
                    "enabled": True,
                    "type": "Gift",
                    "commands": [
                        {
                            "type": "shell",
                            "command": "curl http://localhost",
                            "multiplier": 1,
                            "title": "",
                            "subtitle": "",
                            "duration": 3,
                            "overlay_name": "default",
                        }
                    ],
                }
            ]
        )
        assert "12345:&curl http://localhost" in raw

    def test_comment_placeholder_on_non_comment_trigger_is_error(self):
        svc = ActionsService()
        triggers = [
            {
                "name": "follow",
                "enabled": True,
                "type": "Event",
                "commands": [
                    {"type": "vanilla", "command": "say {comment}", "multiplier": 1}
                ],
            }
        ]
        diags = svc.validate_triggers(triggers)
        assert any(d["code"] == "COMMENT_PLACEHOLDER_WRONG_TRIGGER" for d in diags)
        assert all(
            d["code"] != "COMMENT_PLACEHOLDER_WRONG_TRIGGER" or d["severity"] == "ERROR"
            for d in diags
        )

    def test_comment_placeholder_on_comment_trigger_allowed(self):
        svc = ActionsService()
        triggers = [
            {
                "name": "comment",
                "enabled": True,
                "type": "Event",
                "commands": [
                    {"type": "vanilla", "command": "say {comment}", "multiplier": 1}
                ],
            }
        ]
        diags = svc.validate_triggers(triggers)
        assert not any(d["code"] == "COMMENT_PLACEHOLDER_WRONG_TRIGGER" for d in diags)

    def test_placeholder_in_shell_is_warning(self):
        svc = ActionsService()
        triggers = [
            {
                "name": "follow",
                "enabled": True,
                "type": "Event",
                "commands": [
                    {"type": "shell", "command": "curl {user}", "multiplier": 1}
                ],
            }
        ]
        diags = svc.validate_triggers(triggers)
        assert any(d["code"] == "PLACEHOLDER_IN_SHELL" for d in diags)
        shell = next(d for d in diags if d["code"] == "PLACEHOLDER_IN_SHELL")
        assert shell["severity"] == "WARNING"

    def test_no_placeholder_in_shell_no_warning(self):
        svc = ActionsService()
        triggers = [
            {
                "name": "follow",
                "enabled": True,
                "type": "Event",
                "commands": [
                    {"type": "shell", "command": "curl static", "multiplier": 1}
                ],
            }
        ]
        diags = svc.validate_triggers(triggers)
        assert not any(d["code"] == "PLACEHOLDER_IN_SHELL" for d in diags)

    def test_builtin_random_script_not_unregistered(self):
        svc = ActionsService()
        triggers = [
            {
                "name": "gift",
                "enabled": True,
                "type": "Event",
                "commands": [{"type": "script", "command": "random", "multiplier": 1}],
            }
        ]
        diags = svc.validate_triggers(triggers)
        assert not any(d["code"] == "UNREGISTERED_SCRIPT" for d in diags)

    def test_unknown_script_still_warns(self):
        svc = ActionsService()
        triggers = [
            {
                "name": "gift",
                "enabled": True,
                "type": "Event",
                "commands": [
                    {"type": "script", "command": "not_a_real_script", "multiplier": 1}
                ],
            }
        ]
        diags = svc.validate_triggers(triggers)
        assert any(d["code"] == "UNREGISTERED_SCRIPT" for d in diags)

    def test_serializes_shell_with_multiplier(self):
        svc = ActionsService()
        raw = svc.serialize(
            [
                {
                    "name": "12345",
                    "enabled": True,
                    "type": "Gift",
                    "commands": [
                        {
                            "type": "shell",
                            "command": "echo hi",
                            "multiplier": 3,
                            "title": "",
                            "subtitle": "",
                            "duration": 3,
                            "overlay_name": "default",
                        }
                    ],
                }
            ]
        )
        assert "12345:&echo hi x3" in raw


class TestWriteRawAtomic:
    """P1-06: unique temp files, os.replace and a write lock."""

    def test_write_leaves_no_temp_files(self, tmp_path):
        target_dir = tmp_path / "actions"
        target_dir.mkdir()
        svc = ActionsService()
        svc._actions_path = target_dir / "actions.mca"

        svc.write_raw("follow:/say hi\n", backup=False)

        assert svc.read_raw() == "follow:/say hi\n"
        assert [p.name for p in target_dir.iterdir()] == ["actions.mca"]

    def test_concurrent_writes_are_serialized(self, tmp_path):
        import threading

        target_dir = tmp_path / "actions"
        target_dir.mkdir()
        svc = ActionsService()
        svc._actions_path = target_dir / "actions.mca"
        contents = [f"follow:/say {i}\n" for i in range(10)]

        threads = [
            threading.Thread(
                target=svc.write_raw, args=(text,), kwargs={"backup": False}
            )
            for text in contents
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)

        assert svc.read_raw() in contents
        leftovers = [p.name for p in target_dir.iterdir() if p.name != "actions.mca"]
        assert leftovers == []
