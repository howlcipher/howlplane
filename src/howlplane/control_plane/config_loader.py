#!/usr/bin/env python3
import math
import os
import re
import stat
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tomllib
from typing import Dict, List, Literal, Optional

import yaml
from pydantic import BaseModel, Field, ValidationInfo, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from howlplane.control_plane.secret_manager import SecretManager

MAX_CONFIG_FILE_BYTES = 1024 * 1024


def _read_config_bytes(path: Path) -> bytes:
    """Read a regular configuration file up to MAX_CONFIG_FILE_BYTES without blocking."""
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0)
    fd = os.open(path, flags)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError(f"Configuration path is not a regular file: {path}")
        with os.fdopen(fd, "rb", closefd=False) as handle:
            data = handle.read(MAX_CONFIG_FILE_BYTES + 1)
    finally:
        os.close(fd)
    if len(data) > MAX_CONFIG_FILE_BYTES:
        raise ValueError(f"Configuration file exceeds {MAX_CONFIG_FILE_BYTES} bytes: {path}")
    return data


class _UniqueKeyLoader(yaml.SafeLoader):
    """YAML loader that rejects duplicate configuration keys."""


def _construct_unique_mapping(loader, node, deep=False):
    mapping = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in mapping:
            raise ValueError(f"Duplicate configuration key: {key}")
        mapping[key] = loader.construct_object(value_node, deep=deep)
    return mapping


_UniqueKeyLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG,
    _construct_unique_mapping,
)


def _deep_merge(base: dict, override: dict) -> dict:
    """Returns a recursive mapping merge without mutating either input."""
    merged = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def _resource_local_config(local_data: dict) -> dict:
    """Extracts only supported application overrides from operator TOML."""
    source = local_data.get("ai_resources", local_data)
    if not isinstance(source, dict):
        raise ValueError("ai_resources in local config must be a table/mapping")
    supported = (
        "operating_mode",
        "providers",
        "provider_policy",
        "semantic_recommendation",
        "roles",
    )
    extracted = {key: source[key] for key in supported if key in source}
    if "roles" in local_data and "roles" not in extracted:
        extracted["roles"] = local_data["roles"]
    # One canonical top-level table, read by `workspace_trust.resolve_policy`.
    if "workspace_trust" in local_data:
        extracted["workspace_trust"] = local_data["workspace_trust"]
    if "tui" in local_data:
        extracted["tui"] = local_data["tui"]
    return extracted


class DatabaseSettings(BaseModel):
    chroma_db_path: str = ".chroma"
    pgvector_dsn: str = ""
    mode: str = "sqlite"


class ServerSettings(BaseModel):
    host: str = "0.0.0.0"  # nosec B104
    port: int = 8000
    webhook_secret: str = ""


class AgentsSettings(BaseModel):
    default_language: str = "en_US"
    max_context_tokens: int = 8192


class BackupSettings(BaseModel):
    targets: list = ["documentation"]
    backup_dir: str = "infrastructure/backups"
    filename: str = "library_backup.tar.gz"


class TierModelsSettings(BaseModel):
    tier_1: str = ""
    tier_2: str = ""
    tier_3: str = ""


class TierTimeoutsSettings(BaseModel):
    tier_1: float = 0.0
    tier_2: float = 0.0
    tier_3: float = 0.0


class PayloadPipelineSettings(BaseModel):
    enabled: bool = False
    max_attempts: int = 3
    artifact_dir: str = "logs/payloads"
    preflight: bool = True
    preflight_timeout: float = 120.0
    timeout: float = 600.0
    transport_retries: int = 2
    transport_backoff: float = 2.0
    structured_outputs: bool = True
    tier_models: TierModelsSettings = TierModelsSettings()
    tier_timeouts: TierTimeoutsSettings = TierTimeoutsSettings()


class SkillRouterSettings(BaseModel):
    enabled: bool = True
    top_k: int = 3
    score_threshold: float = 0.0
    max_context_chars: int = 12000
    skills_dir: str = ".agents/skills"


class IndexingSettings(BaseModel):
    collection_name: str = "ai_library_knowledge"
    max_chunk_length: int = 1000
    batch_size: int = 100


class ProviderExecutionProfileSettings(BaseModel):
    """Operator overrides for one provider invocation's tool permissions."""

    extra_allowed_bash: List[str] = Field(default_factory=list)
    disallowed_tools: List[str] = Field(default_factory=list)
    permission_mode: Optional[Literal["acceptEdits", "plan", "manual", "dontAsk"]] = None

    model_config = {"extra": "forbid"}


class ProviderResourceSettings(BaseModel):
    """Operator permission and optional identity constraints for one resource."""

    enabled: bool = True
    interface_id: Optional[str] = None
    model_id: Optional[str] = None
    execution_profile: Optional[ProviderExecutionProfileSettings] = None
    included_entitlement_confirmed: bool = False
    paid_overflow_disabled: bool = False
    entitlement_observed_at: Optional[datetime] = None
    privacy_confirmed: bool = False
    data_region: Literal["unknown", "europe_us", "global"] = "unknown"
    privacy_observed_at: Optional[datetime] = None

    model_config = {"extra": "forbid"}

    @field_validator("entitlement_observed_at", "privacy_observed_at")
    @classmethod
    def entitlement_timestamp_has_timezone(
        cls, value: Optional[datetime], info: ValidationInfo
    ) -> Optional[datetime]:
        if value is not None and value.tzinfo is None:
            raise ValueError(f"{info.field_name} must include a timezone")
        return value

    @field_validator("interface_id", "model_id")
    @classmethod
    def non_blank_optional_identity(cls, value: Optional[str]) -> Optional[str]:
        if value is not None and not value.strip():
            raise ValueError("resource identity overrides cannot be blank")
        return value


def confirmation_freshness_error(
    confirmed: bool,
    observed_at: Optional[datetime],
    unverified_reason: str,
    stale_reason: str,
    at: Optional[datetime] = None,
) -> Optional[str]:
    """Require current operator evidence without presenting it as provider telemetry."""
    if not confirmed or observed_at is None:
        return unverified_reason
    current = at or datetime.now(timezone.utc)
    if observed_at > current + timedelta(minutes=5) or current - observed_at > timedelta(hours=24):
        return stale_reason
    return None


# Reviewed regions per model family. A family that is not listed has no reviewed
# region and fails closed. Kimi needs a Europe or United States region; DeepSeek
# routes globally and must be attested as such.
_MODEL_DATA_REGIONS = {
    "opencode_go": (
        ("opencode-go/kimi-", frozenset({"europe_us"})),
        ("opencode-go/deepseek-", frozenset({"global"})),
    ),
}


def provider_configuration_error(profile, resource_config) -> Optional[str]:
    """Apply profile gates consistently to dry-run selection and direct dispatch."""
    if profile.requires_model_id and not resource_config.model_id:
        return "MODEL_ID_REQUIRED"
    if (
        profile.model_id_pattern
        and resource_config.model_id
        and not re.fullmatch(profile.model_id_pattern, resource_config.model_id)
    ):
        return "INVALID_MODEL_ID"
    if profile.requires_entitlement_confirmation:
        entitlement_error = confirmation_freshness_error(
            resource_config.included_entitlement_confirmed,
            resource_config.entitlement_observed_at,
            "ENTITLEMENT_UNVERIFIED",
            "ENTITLEMENT_STALE",
        )
        if entitlement_error:
            return entitlement_error
        if not resource_config.paid_overflow_disabled:
            return "PAID_OVERFLOW_UNVERIFIED"
    if profile.requires_privacy_confirmation:
        privacy_error = confirmation_freshness_error(
            resource_config.privacy_confirmed,
            resource_config.privacy_observed_at,
            "PRIVACY_UNVERIFIED",
            "PRIVACY_STALE",
        )
        if privacy_error or resource_config.data_region == "unknown":
            return privacy_error or "PRIVACY_UNVERIFIED"
        permitted = _MODEL_DATA_REGIONS.get(profile.provider)
        if permitted is not None and resource_config.model_id:
            base = resource_config.model_id.split("#", 1)[0]
            regions = next(
                (allowed for prefix, allowed in permitted if base.startswith(prefix)), frozenset()
            )
            if resource_config.data_region not in regions:
                return "DATA_REGION_NOT_PERMITTED"
    return None


class ProviderPolicySettings(BaseModel):
    """Economic and deterministic preference policy below hard authority."""

    strategy: Literal["adaptive_capacity", "deterministic"] = "adaptive_capacity"
    subscription_first: bool = True
    prefer_existing_capacity: bool = True
    external_before_local: bool = True
    allow_paid_api: bool = False
    preserve_independent_review: bool = True
    preferred_external: List[str] = Field(default_factory=list)
    preferred_local: List[str] = Field(default_factory=list)
    cooldown_seconds: int = Field(default=300, ge=0, le=86400)
    quota_cooldown_seconds: int = Field(default=21600, ge=0, le=604800)
    session_cooldown_seconds: int = Field(default=14400, ge=0, le=604800)
    max_metered_invocations: Optional[int] = Field(default=None, ge=0)

    model_config = {"extra": "forbid"}

    @model_validator(mode="after")
    def validate_economic_budget(self):
        if (
            not self.allow_paid_api
            and self.max_metered_invocations not in (None, 0)
        ):
            raise ValueError(
                "max_metered_invocations cannot authorize spend when allow_paid_api is false"
            )
        return self


class WorkspaceTrustSettings(BaseModel):
    """Unattended workspace trust policy; see documentation/WORKSPACE_TRUST.md."""

    policy: Literal["strict", "prepare", "bypass"] = "prepare"

    @field_validator("policy", mode="before")
    @classmethod
    def normalize_policy(cls, value):
        return value.strip().lower() if isinstance(value, str) else value


class SemanticRecommendationSettings(BaseModel):
    """Plane-owned policy for optional HowlInstinct resource judgments.

    HowlInstinct judges; these settings decide what Plane does with a judgment.
    There is deliberately no default margin: enabling the feature without
    choosing a threshold is a configuration error, never a hidden cutoff.
    """

    mode: Literal["off", "shadow", "active"] = "off"
    provider: Literal["howlinstinct"] = "howlinstinct"
    command: str = "howlinstinct"
    minimum_instinct_margin: Optional[float] = None
    timeout_seconds: float = 5.0
    decision_roles: List[str] = Field(
        default_factory=lambda: ["implementation", "remediation"]
    )
    on_low_confidence: Literal["deterministic"] = "deterministic"
    strict: bool = False
    allow_in_local_only: bool = False

    model_config = {"extra": "forbid"}

    @model_validator(mode="after")
    def validate_enabled_policy(self):
        if self.mode == "off":
            return self
        margin = self.minimum_instinct_margin
        if margin is None or not math.isfinite(margin) or not (0.0 <= margin <= 1.0):
            raise ValueError(
                "semantic_recommendation.minimum_instinct_margin must be set "
                "to a value between 0 and 1 when mode is not 'off'."
            )
        if not math.isfinite(self.timeout_seconds) or self.timeout_seconds <= 0:
            raise ValueError(
                "semantic_recommendation.timeout_seconds must be positive and finite."
            )
        if not self.command.strip():
            raise ValueError("semantic_recommendation.command must not be empty.")
        return self


class TuiSettings(BaseModel):
    """Bounds for `howlplane tui` (ADR 0010). Every limit is finite and validated.

    Each event runs the TUI's HowlFrame handler with no capability grant and
    a fresh budget: ``max_instructions`` and ``max_memory_bytes`` become
    ``--max-event-instructions`` and ``--max-event-memory-bytes``, and
    ``max_step_bytes`` bounds the state carried between events
    (``--max-state-bytes``). ``step_deadline_seconds`` applied to the retired
    per-step reducer process (ADR 0009); it is still accepted so existing
    configuration keeps loading, and has no effect.
    """

    # A reducer step measured at most about 610 instructions with seven
    # resources (TUI-01); the default leaves room for much larger pools.
    max_instructions: int = Field(default=50_000, ge=1_000, le=10_000_000)
    max_memory_bytes: int = Field(default=16 * 1024 * 1024, ge=1024 * 1024, le=256 * 1024 * 1024)
    step_deadline_seconds: float = Field(default=5.0, gt=0, le=60)
    max_step_bytes: int = Field(default=1024 * 1024, ge=16 * 1024, le=16 * 1024 * 1024)
    max_objective_chars: int = Field(default=4000, ge=1, le=100_000)
    progress_poll_seconds: float = Field(default=1.0, ge=0.1, le=30)
    cancel_grace_seconds: float = Field(default=10.0, gt=0, le=300)

    model_config = {"extra": "forbid"}


class AppSettings(BaseSettings):
    operating_mode: Literal["local_only", "connected"] = "local_only"
    llm_model: str = "ollama/qwen3:30b-instruct"
    llm_timeout: float = 600.0
    preflight: bool = True
    mcp_connect_timeout: float = 30.0
    gemini_api_key: str = ""
    anthropic_api_key: str = ""
    database: DatabaseSettings = DatabaseSettings()
    server: ServerSettings = ServerSettings()
    agents: AgentsSettings = AgentsSettings()
    backup: BackupSettings = BackupSettings()
    skill_router: SkillRouterSettings = SkillRouterSettings()
    indexing: IndexingSettings = IndexingSettings()
    payload_pipeline: PayloadPipelineSettings = PayloadPipelineSettings()
    providers: Dict[str, ProviderResourceSettings] = Field(default_factory=dict)
    provider_policy: ProviderPolicySettings = ProviderPolicySettings()
    semantic_recommendation: SemanticRecommendationSettings = (
        SemanticRecommendationSettings()
    )
    roles: dict = Field(default_factory=dict)
    workspace_trust: WorkspaceTrustSettings = WorkspaceTrustSettings()
    tui: TuiSettings = TuiSettings()
    active_mcps: list = []
    mcp_servers: dict = {}

    model_config = SettingsConfigDict(
        env_file=".env", env_nested_delimiter="__", extra="ignore"
    )

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls,
        init_settings,
        env_settings,
        dotenv_settings,
        file_secret_settings,
    ):
        return (
            env_settings,
            dotenv_settings,
            init_settings,
            file_secret_settings,
        )


class ConfigLoader:
    """
    A class to load and provide access to configuration settings,
    as well as common directory paths to apply DRY principles.
    """

    def __init__(self, config_path=None, local_config_path=None):
        """
        Initializes the ConfigLoader and calculates common paths.
        """
        self.script_dir = str(Path(__file__).resolve().parent)
        self.repo_root = str(Path(__file__).resolve().parents[3])

        if config_path is None:
            self.config_path = os.path.join(self.repo_root, "config", "settings.yaml")
        else:
            self.config_path = config_path

        yaml_data = {}
        if os.path.exists(self.config_path):
            raw_yaml = _read_config_bytes(Path(self.config_path)).decode("utf-8")
            loader = _UniqueKeyLoader(raw_yaml)
            try:
                loaded_yaml = loader.get_single_data()
            finally:
                loader.dispose()
            if loaded_yaml is None:
                yaml_data = {}
            elif not isinstance(loaded_yaml, dict):
                raise ValueError(
                    f"Configuration file must contain a top-level mapping: {self.config_path}"
                )
            else:
                yaml_data = loaded_yaml

        # Kept so `howlplane config` can report which layer supplied a value.
        self.file_layer = yaml_data
        self.local_layer = {}

        local_candidate = local_config_path
        if local_candidate is None and config_path is None:
            local_candidate = (
                os.environ.get("HOWLPLANE_LOCAL_CONFIG")
                or Path.home() / ".config" / "howlplane" / "config.toml"
            )
        self.local_config_path = (
            Path(local_candidate).expanduser() if local_candidate else None
        )
        if self.local_config_path and self.local_config_path.exists():
            local_text = _read_config_bytes(self.local_config_path).decode("utf-8")
            local_data = tomllib.loads(local_text)
            self.local_layer = _resource_local_config(local_data)
            yaml_data = _deep_merge(yaml_data, self.local_layer)

        # Load pydantic settings prioritizing .env over yaml_data
        self.settings = AppSettings(**yaml_data)

        # Override with Secret Manager if configured
        secret_mgr = SecretManager()
        if os.environ.get("USE_AWS_SECRETS_MANAGER") == "true":
            aws_api_key = secret_mgr.get_secret("GEMINI_API_KEY")
            if aws_api_key:
                self.settings.gemini_api_key = aws_api_key

            aws_anthropic_key = secret_mgr.get_secret("ANTHROPIC_API_KEY")
            if aws_anthropic_key:
                self.settings.anthropic_api_key = aws_anthropic_key

            aws_webhook = secret_mgr.get_secret("WEBHOOK_SECRET")
            if aws_webhook:
                self.settings.server.webhook_secret = aws_webhook

        self.config = self.settings.model_dump()

    def get(self, key, default=None):
        """
        Retrieves a value from the configuration using the provided key.
        """
        return self.config.get(key, default)

    def get_repo_root(self):
        """
        Returns the root directory of the repository.
        """
        return self.repo_root

    def is_local_only(self) -> bool:
        """
        Returns True if the operating mode is 'local_only'.
        """
        return self.get("operating_mode", "local_only") == "local_only"

    def is_connected(self) -> bool:
        """
        Returns True if the operating mode is 'connected'.
        """
        return self.get("operating_mode", "local_only") == "connected"


def get_default_loader() -> "ConfigLoader":
    """Build the shared loader on first use, not at import.

    Constructing it validates the environment, so doing that at import killed
    every command (including ``howlplane config validate``) with a raw pydantic
    traceback before the CLI could explain it. ``default_loader`` and ``config``
    stay importable for backward compatibility through ``__getattr__``; the
    first access builds and caches them in module globals, so tests can still
    replace them with ``monkeypatch.setattr``.
    """
    loader = globals().get("default_loader")
    if loader is None:
        loader = ConfigLoader()
        globals()["default_loader"] = loader
        globals()["config"] = loader.config
    return loader


def __getattr__(name):
    if name == "default_loader":
        return get_default_loader()
    if name == "config":
        get_default_loader()
        return globals()["config"]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def load_config():
    """
    Legacy function to load config directly.
    """
    return get_default_loader().config


def is_local_only() -> bool:
    """
    Convenience function to check if the current configuration enforces local_only mode.
    """
    return get_default_loader().is_local_only()


def is_connected() -> bool:
    """
    Convenience function to check if the current configuration permits connected mode.
    """
    return get_default_loader().is_connected()


def main():
    """
    Main entry point for testing the ConfigLoader.
    """
    print(f"Loaded config: {get_default_loader().config}")


if __name__ == "__main__":
    main()


def get_chroma_db_path():
    """
    Returns the absolute path to the ChromaDB directory.
    """
    loader = get_default_loader()
    db_path = loader.get("database", {}).get("chroma_db_path", ".chromadb")
    return os.path.abspath(os.path.join(loader.get_repo_root(), db_path))


def resolve_utility_llm(cfg=None):
    """
    Picks a fast, cheap LiteLLM model for internal utility calls (query
    expansion, content verification) based on whichever provider API key
    is configured. Returns a (model, api_key) tuple, or (None, None) if
    no provider key is available.
    """
    cfg = cfg or get_default_loader().config
    gemini_key = cfg.get("gemini_api_key") or os.environ.get("GEMINI_API_KEY")
    if gemini_key:
        return "gemini/gemini-1.5-flash", gemini_key

    anthropic_key = cfg.get("anthropic_api_key") or os.environ.get(
        "ANTHROPIC_API_KEY"
    )
    if anthropic_key:
        return "anthropic/claude-haiku-4-5-20251001", anthropic_key

    return None, None
