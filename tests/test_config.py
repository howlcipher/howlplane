import os
import sys
import pytest
from pydantic import ValidationError

sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
from howlplane.control_plane.config_loader import (
    load_config,
    get_chroma_db_path,
    is_local_only,
    is_connected,
    AppSettings,
    ConfigLoader,
    MAX_CONFIG_FILE_BYTES,
    SemanticRecommendationSettings,
)


def test_load_config():
    config = load_config()
    assert isinstance(config, dict)
    assert "database" in config
    assert "mode" in config["database"]
    assert "operating_mode" in config
    assert config["operating_mode"] in ("local_only", "connected")


def test_get_chroma_db_path():
    path = get_chroma_db_path()
    assert os.path.isabs(path)
    assert "chroma" in path.lower()


def test_operating_mode_defaults_and_helpers():
    settings = AppSettings()
    assert settings.operating_mode == "local_only"

    # An explicit canonical path deliberately bypasses operator-local overlay.
    loader = ConfigLoader(
        config_path=os.path.join(
            os.path.dirname(__file__), "..", "config", "settings.yaml"
        )
    )
    assert loader.is_local_only() is True
    assert loader.is_connected() is False
    assert is_local_only() is not is_connected()


def test_operating_mode_connected():
    settings = AppSettings(operating_mode="connected")
    assert settings.operating_mode == "connected"


def test_operating_mode_invalid_raises():
    with pytest.raises(ValidationError):
        AppSettings(operating_mode="unrestricted_cloud")


def test_operator_local_resource_configuration_overlays_canonical(tmp_path):
    canonical = tmp_path / "settings.yaml"
    canonical.write_text('operating_mode: "local_only"\n', encoding="utf-8")
    local = tmp_path / "config.toml"
    local.write_text(
        """
[ai_resources]
operating_mode = "connected"
[ai_resources.providers.codex]
enabled = true
[ai_resources.provider_policy]
allow_paid_api = false
""".strip(),
        encoding="utf-8",
    )

    loader = ConfigLoader(config_path=canonical, local_config_path=local)

    assert loader.settings.operating_mode == "connected"
    assert loader.settings.providers["codex"].enabled is True
    assert loader.settings.provider_policy.allow_paid_api is False


def test_duplicate_canonical_keys_fail_validation(tmp_path):
    canonical = tmp_path / "duplicate.yaml"
    canonical.write_text(
        "operating_mode: local_only\noperating_mode: connected\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="Duplicate configuration key"):
        ConfigLoader(config_path=canonical)


def test_paid_budget_cannot_conflict_with_paid_api_prohibition():
    with pytest.raises(ValidationError, match="cannot authorize spend"):
        AppSettings(provider_policy={
            "allow_paid_api": False,
            "max_metered_invocations": 2,
        })


def _load_layer(tmp_path, layer, target):
    missing_yaml = tmp_path / "absent.yaml"
    missing_toml = tmp_path / "absent.toml"
    if layer == "yaml":
        return ConfigLoader(config_path=target, local_config_path=missing_toml)
    return ConfigLoader(config_path=missing_yaml, local_config_path=target)


@pytest.mark.parametrize("content", ["- a\n", "[]\n", "text\n", "42\n", "false\n"])
def test_non_mapping_yaml_raises_value_error(tmp_path, content):
    cfg = tmp_path / "settings.yaml"
    cfg.write_text(content, encoding="utf-8")
    with pytest.raises(ValueError, match="top-level mapping"):
        _load_layer(tmp_path, "yaml", cfg)


@pytest.mark.parametrize("content", ["", "# comment only\n"])
def test_empty_yaml_uses_defaults(tmp_path, content):
    cfg = tmp_path / "settings.yaml"
    cfg.write_text(content, encoding="utf-8")
    loader = _load_layer(tmp_path, "yaml", cfg)
    assert loader.file_layer == {}
    assert loader.settings.operating_mode == "local_only"


@pytest.mark.parametrize("layer", ["yaml", "toml"])
@pytest.mark.parametrize(
    "kind,pattern",
    [
        ("invalid_utf8", None),
        ("oversize", "exceeds"),
        ("directory", "not a regular file"),
        ("fifo", "not a regular file"),
    ],
)
def test_bad_config_files_raise_value_error(tmp_path, layer, kind, pattern):
    target = tmp_path / f"bad_{kind}"
    if kind == "invalid_utf8":
        target.write_bytes(b"\xff\xfe")
    elif kind == "oversize":
        target.write_bytes(b"#" * (MAX_CONFIG_FILE_BYTES + 1))
    elif kind == "directory":
        target.mkdir()
    elif kind == "fifo":
        if not hasattr(os, "mkfifo"):
            pytest.skip("os.mkfifo is unavailable on this platform")
        os.mkfifo(target)
    with pytest.raises(ValueError, match=pattern):
        _load_layer(tmp_path, layer, target)


@pytest.mark.parametrize(
    "layer,prefix",
    [
        ("yaml", b'operating_mode: "connected"\n# '),
        ("toml", b'operating_mode = "connected"\n# '),
    ],
)
def test_exact_limit_config_loads(tmp_path, layer, prefix):
    target = tmp_path / f"exact.{layer}"
    payload = prefix + b"a" * (MAX_CONFIG_FILE_BYTES - len(prefix))
    assert len(payload) == MAX_CONFIG_FILE_BYTES
    target.write_bytes(payload)
    loader = _load_layer(tmp_path, layer, target)
    assert loader.settings.operating_mode == "connected"


def test_absent_config_files_use_defaults(tmp_path):
    loader = ConfigLoader(
        config_path=tmp_path / "missing.yaml",
        local_config_path=tmp_path / "missing.toml",
    )
    assert loader.file_layer == {}
    assert loader.local_layer == {}
    assert loader.settings.operating_mode == "local_only"


@pytest.mark.parametrize(
    "toml_body",
    ['ai_resources = "bad"\n', "ai_resources = 42\n", 'ai_resources = ["a"]\n'],
)
def test_non_table_ai_resources_raises_value_error(tmp_path, toml_body):
    local = tmp_path / "config.toml"
    local.write_text(toml_body, encoding="utf-8")
    with pytest.raises(ValueError, match="must be a table/mapping"):
        _load_layer(tmp_path, "toml", local)


@pytest.mark.parametrize("timeout", [float("nan"), float("inf"), float("-inf")])
def test_semantic_non_finite_timeout_rejected(timeout):
    with pytest.raises(ValueError, match="timeout_seconds"):
        SemanticRecommendationSettings(
            mode="shadow",
            minimum_instinct_margin=0.4,
            timeout_seconds=timeout,
        )


def test_semantic_nan_timeout_in_toml_rejected(tmp_path):
    local = tmp_path / "config.toml"
    local.write_text(
        '[ai_resources.semantic_recommendation]\n'
        'mode = "shadow"\n'
        'minimum_instinct_margin = 0.4\n'
        'timeout_seconds = nan\n',
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="timeout_seconds"):
        _load_layer(tmp_path, "toml", local)


@pytest.mark.parametrize("margin", [float("nan"), float("inf")])
def test_semantic_non_finite_margin_rejected(margin):
    with pytest.raises(ValueError, match="minimum_instinct_margin"):
        SemanticRecommendationSettings(
            mode="shadow",
            minimum_instinct_margin=margin,
        )
