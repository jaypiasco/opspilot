import pytest

from packages.core.config import Settings
from services.api.app.security import auth


@pytest.fixture(autouse=True)
def enable_local_operator_auth_for_unit_tests(monkeypatch):
    settings = Settings(
        _env_file=None,
        enable_local_operator_auth=True,
        control_plane_jwt_secret="unit-test-local-jwt-secret-long-enough",
    )
    monkeypatch.setattr(auth, "get_settings", lambda: settings)
