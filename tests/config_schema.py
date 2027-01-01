# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Validating the configuration with JSON Schema, and converting the valid values."""

import pytest

from _canary import config
from _canary.config import schemas
from _canary.config.config import ConfigError
from _canary.util.schema import SchemaError
from _canary.util.schema import validate


@pytest.mark.parametrize(
    "data,message",
    [
        ({"cache": {"dirr": "/tmp"}}, "cache: Additional properties are not allowed ('dirr'"),
        ({"timeout": {"fast": "abc"}}, "timeout:fast: 'abc' is not a duration"),
        ({"timeout": {"fast": 0}}, "timeout: fast must be > 0, got 0"),
        ({"timeout": {"multiplier": -1}}, "timeout: multiplier must be > 0, got -1"),
        ({"timeout": {"session": 0}}, "timeout: session must be > 0, got 0"),
        ({"timeout": {"multiplier": "inf"}}, "timeout: multiplier must be finite"),
        ({"timeout": {"fast": float("nan")}}, "timeout: Invalid duration nan"),
        ({"debug": "maybe"}, "debug: 'maybe' is not a boolean"),
        ({"log_level": "loud"}, "log_level: 'loud' is not a log level"),
        ({"workspace": {"view": {"mode": "bogus"}}}, "workspace:view:mode: 'bogus' is not one of"),
        ({"aliases": {"a": 1}}, "aliases:a: 1 is not of type 'string'"),
        ({"plugins": [{"path": "p"}]}, "plugins:0: 'name' is a required property"),
        ({"plugins": [3]}, "plugins:0: 3 matches none of"),
    ],
)
def test_an_invalid_setting_is_named_by_its_path(data, message):
    with pytest.raises(SchemaError) as e:
        schemas.validate_config(data)
    assert str(e.value).startswith(message)


def test_a_section_no_one_added_is_left_out():
    assert schemas.validate_config({"not_a_section": {"x": 1}, "debug": True}) == {"debug": True}


def test_valid_values_are_converted():
    settings = schemas.validate_config(
        {
            "debug": "off",
            "no_pager": "Yes",
            "log_level": "debug",
            "timeout": {"fast": "1m", "long": 90},
            "console_style": {"live": "no", "progress_interval": "2"},
            "workspace": {"view": {"mode": "copy"}},
        }
    )
    assert settings["debug"] is False and settings["no_pager"] is True
    assert settings["log_level"] == "DEBUG"
    assert settings["timeout"] == {"fast": 60.0, "long": 90.0}
    assert settings["console_style"] == {"live": False, "progress_interval": 2.0}
    assert settings["workspace"]["view"] == {**schemas.default_view, "mode": "copy"}


def test_validating_copies_the_data():
    data = {"timeout": {"fast": "1m"}, "aliases": {"a": "b"}}
    settings = schemas.validate_config(data)
    settings["aliases"]["a"] = "c"
    assert data == {"timeout": {"fast": "1m"}, "aliases": {"a": "b"}}


def test_canary_environment_variables_give_settings():
    settings = schemas.environment_settings(
        {
            "CANARY_DEBUG": "1",
            "CANARY_LOG_LEVEL": "warning",
            "CANARY_PLUGINS": "a, b,",
            "CANARY_TIMEOUT_FAST": "30s",
            "CANARY_NOT_A_SETTING": "x",
        }
    )
    assert settings == {
        "debug": True,
        "log_level": "WARNING",
        "plugins": ["a", "b"],
        "timeout": {"fast": 30.0},
    }
    with pytest.raises(SchemaError, match="CANARY_TIMEOUT_FAST: 'soon' is not a duration"):
        schemas.environment_settings({"CANARY_TIMEOUT_FAST": "soon"})


def test_a_plugin_section_is_validated_and_normalized():
    schema = {
        "type": "object",
        "properties": {"level": {"type": "integer", "minimum": 0}},
        "additionalProperties": False,
    }

    def normalize(section):
        if section.get("level", 0) > 9:
            raise ValueError("level is at most 9")
        return {"level": 1, **section}

    with config.override() as cfg:
        cfg.add_section("test_section", schema, normalize=normalize)
        cfg.set("test_section", {})
        assert cfg.get("test_section:level") == 1
        with pytest.raises(ConfigError, match="test_section:level: -1 is less than"):
            cfg.set("test_section:level", -1)
        with pytest.raises(ConfigError, match="test_section: level is at most 9"):
            cfg.set("test_section:level", 10)


def test_a_section_schema_must_be_a_json_schema():
    import jsonschema

    with config.override() as cfg:
        with pytest.raises(jsonschema.SchemaError):
            cfg.add_section("test_section", {"type": "mapping"})


def test_the_plugin_sections_accept_what_they_should():
    with config.override():
        schemas.validate_config(
            {
                "exec_prefix": None,
                "hpc": {"exec_prefix": None},
                "flux": {"exec_prefix": "/tmp"},
                "history": {"mode": "r"},
                "server": {"retain_days": 3, "principals": {"alice": ["read"], 1002: ["work"]}},
            }
        )
        for data, message in [
            ({"server": {"retain_days": 0}}, "server:retain_days: 0 is less than the minimum"),
            ({"server": {"principals": {"a": ["root"]}}}, "server:principals:a:0: 'root'"),
            ({"history": {"mode": "x"}}, "history:mode: 'x' is not one of"),
            ({"resource_pool": {"cpus": 4}}, "resource_pool: 'cpus' is not a setting of the pool"),
        ]:
            with pytest.raises(SchemaError) as e:
                schemas.validate_config(data)
            assert str(e.value).startswith(message)


def test_a_resource_pool_section_has_its_ids_and_defaults():
    with config.override():
        settings = schemas.validate_config(
            {"resource_pool": {"nodes": [{"id": 1, "resources": {"cpus": [{"id": 0}]}}]}}
        )
    assert settings["resource_pool"]["nodes"] == [
        {"id": "1", "additional_properties": {}, "resources": {"cpus": [{"id": "0", "slots": 1}]}}
    ]


def test_validate_names_the_path_below_where():
    schema = {"type": "array", "items": {"type": "object", "required": ["root"]}}
    with pytest.raises(SchemaError, match=r"^testpaths:1: 'root' is a required property$"):
        validate([{"root": "a"}, {}], schema, where="testpaths")
