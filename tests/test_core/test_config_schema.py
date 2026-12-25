"""Tests for the declarative main configuration schema (``core.config_schema``)."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from core import config_schema
from core.validation_framework import validate_config_schema

REPO_ROOT = Path(__file__).resolve().parent.parent.parent


class TestSchemaParity:
    """Ensure generated artifacts stay in sync with the schema source."""

    def test_rendered_yaml_matches_defaults_template(self) -> None:
        template = (REPO_ROOT / "defaults" / "config.yaml").read_text(encoding="utf-8")
        assert config_schema.render_config_yaml() == template

    def test_field_defaults_match_yaml_template(self) -> None:
        template = (REPO_ROOT / "defaults" / "config.yaml").read_text(encoding="utf-8")
        assert config_schema.get_config_defaults() == yaml.safe_load(template)

    def test_generated_gui_schema_matches_checked_in_module(self) -> None:
        module = (
            REPO_ROOT / "templates" / "gui" / "js" / "app-65-config-schema.js"
        ).read_text(encoding="utf-8")
        assert config_schema.render_gui_schema_js() == module

    def test_sidebar_categories_match_content_section_order(self) -> None:
        """The grouped sidebar and the flat section cards must share one order."""
        payload = config_schema.get_gui_schema_payload()
        sidebar_order = [key for keys in payload["categories"].values() for key in keys]
        assert sidebar_order == payload["section_order"]

    def test_every_top_level_yaml_key_has_a_field(self) -> None:
        defaults = config_schema.get_config_defaults()
        fields = {f.path.split(".")[0] for f in config_schema.get_fields()}
        assert set(defaults) <= fields


class TestSchemaDeclarations:
    def test_schema_payload_declares_sections_and_secrets(self) -> None:
        payload = config_schema.get_config_schema_payload()
        keys = {s["key"] for s in payload["sections"]}
        assert {"tiktok", "rcon", "shell_actions", "builtins", "instances"} <= keys
        assert set(payload["secret_paths"]) == {"api_key", "rcon.password"}
        assert payload["categories"] == list(config_schema.CATEGORIES)

    def test_widgets_are_declared_for_custom_editors(self) -> None:
        assert config_schema.get_field("like_triggers").widget == "like-triggers"
        assert config_schema.get_field("overlay.overlays").widget == "overlay-slots"
        assert (
            config_schema.get_field("outbound.channels").widget == "outbound-channels"
        )
        assert config_schema.get_field("builtins.random.triggers").widget == "tags"

    def test_normalized_path_lookup(self) -> None:
        assert config_schema.get_field("like_triggers[3].every") is not None
        assert config_schema.get_field("like_triggers[0].enabled") is not None

    def test_api_port_is_advanced_with_valid_range(self) -> None:
        field = config_schema.get_field("api.port")
        assert field is not None
        assert field.advanced is True
        assert field.min == 1
        assert field.max == 65535


class TestSchemaValidation:
    def test_default_config_passes_backend_validation(self) -> None:
        validate_config_schema(config_schema.get_config_defaults())

    def test_nested_type_mismatch_raises_type_error(self) -> None:
        with pytest.raises(TypeError, match="analytics must be dict"):
            config_schema.validate_config_data({"analytics": [1, 2]})

    def test_pattern_and_range_constraints(self) -> None:
        with pytest.raises(ValueError, match="4G"):
            config_schema.validate_config_data({"java": {"xms": "invalid"}})
        with pytest.raises(ValueError, match=">= 0"):
            config_schema.validate_config_data({"shutdown": {"delay_seconds": -1}})
        with pytest.raises(ValueError, match="<= 3600"):
            config_schema.validate_config_data({"shutdown": {"delay_seconds": 9999}})

    def test_strict_mode_enforces_gui_only_constraints(self) -> None:
        cfg = {"tiktok": {"user": "your_tiktok_username"}, "rcon": {"password": ""}}
        config_schema.validate_config_data(cfg)
        with pytest.raises(ValueError, match="default username"):
            config_schema.validate_config_data(cfg, strict=True)

    def test_version_string_and_float_are_both_accepted(self) -> None:
        validate_config_schema({"config_version": "1.2"})
        validate_config_schema({"config_version": 1.2})
