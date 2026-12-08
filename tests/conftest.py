import os
import pytest


@pytest.fixture(scope="session", autouse=True)
def isolate_keyring_service():
    old = os.environ.get("ONI_KEYRING_SERVICE")
    os.environ["ONI_KEYRING_SERVICE"] = "ONI-tests"
    yield
    if old is None:
        os.environ.pop("ONI_KEYRING_SERVICE", None)
    else:
        os.environ["ONI_KEYRING_SERVICE"] = old
