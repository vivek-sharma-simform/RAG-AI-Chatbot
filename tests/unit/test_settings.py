import pytest
from pydantic import ValidationError

from core.settings import Settings


def test_defaults_point_at_local_stack(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("QDRANT_URL", raising=False)
    settings = Settings(_env_file=None)
    assert settings.qdrant_url == "http://localhost:6333"
    assert settings.database_url_readonly.hosts()[0]["username"] == "finsight_ro"


def test_env_vars_override_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QDRANT_URL", "https://example.qdrant.io")
    monkeypatch.setenv("MAX_AGENT_STEPS", "5")
    settings = Settings(_env_file=None)
    assert settings.qdrant_url == "https://example.qdrant.io"
    assert settings.max_agent_steps == 5


def test_secrets_are_masked_in_repr(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GROQ_API_KEY", "sk-very-secret")
    settings = Settings(_env_file=None)
    assert "sk-very-secret" not in repr(settings)
    assert settings.groq_api_key is not None
    assert settings.groq_api_key.get_secret_value() == "sk-very-secret"


def test_agent_step_budget_is_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MAX_AGENT_STEPS", "500")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)
