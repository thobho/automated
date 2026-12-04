"""Local and test runs never use the pirx dev instance's database (T79, #285)."""

import importlib
import sys

import pytest

from config.settings import guard

DEV_URL = "postgres://artysci:secret@127.0.0.1:54320/artysci"


def _load(module: str):
    sys.modules.pop(module, None)
    return importlib.import_module(module)


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A home directory with the dev instance's env file."""
    monkeypatch.setenv("HOME", str(tmp_path))
    env_file = tmp_path / ".config" / "artysci-dla-szkol" / "pirx.env"
    env_file.parent.mkdir(parents=True)
    env_file.write_text(f"DJANGO_SECRET_KEY=x\nDATABASE_URL={DEV_URL}\n")
    return tmp_path


@pytest.fixture
def clean_env(monkeypatch, tmp_path):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))  # no pirx.env unless a test writes one
    # a developer's .env must not leak into the dev settings module
    monkeypatch.setattr("environ.Env.read_env", classmethod(lambda cls, *a, **k: None))


def test_dev_default_is_the_local_database(clean_env):
    dev = _load("config.settings.dev")
    assert dev.DATABASES["default"]["NAME"] == "artysci_local"
    assert dev.DATABASES["default"]["PORT"] == 54320


def test_dev_refuses_the_dev_instance_database(clean_env, home, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", DEV_URL)
    with pytest.raises(guard.DevInstanceDatabaseError) as error:
        _load("config.settings.dev")
    message = str(error.value)
    assert "artysci_local" in message and "unset DATABASE_URL" in message
    assert "127.0.0.1:54320/artysci" in message
    assert "secret" not in message  # the password is hidden


def test_dev_refuses_localhost_spelling_and_other_credentials(clean_env, home, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgres://other:pw@localhost:54320/artysci")
    with pytest.raises(guard.DevInstanceDatabaseError):
        _load("config.settings.dev")


def test_test_settings_refuse_the_dev_instance_database(clean_env, home, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", DEV_URL)
    with pytest.raises(guard.DevInstanceDatabaseError):
        _load("config.settings.test")


@pytest.mark.parametrize(
    "url",
    [
        "postgres://artysci:artysci@127.0.0.1:54320/artysci_local",
        "postgres://artysci:artysci@127.0.0.1:5432/artysci",  # other port
        "postgres://artysci:artysci@db.example:54320/artysci",  # other host
    ],
)
def test_other_databases_are_fine(clean_env, home, monkeypatch, url):
    monkeypatch.setenv("DATABASE_URL", url)
    assert _load("config.settings.dev").DATABASES["default"]["NAME"]
    assert _load("config.settings.test").DATABASES["default"]["NAME"]


def test_no_pirx_env_means_no_guard(clean_env, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", DEV_URL)
    assert _load("config.settings.dev").DATABASES["default"]["NAME"] == "artysci"


def test_pirx_settings_are_not_guarded(home, monkeypatch):
    for name, value in {
        "DJANGO_SECRET_KEY": "x" * 50,
        "DJANGO_ALLOWED_HOSTS": "localhost",
        "DATABASE_URL": DEV_URL,
        "MEDIA_PUBLIC_BASE_URL": "http://127.0.0.1:8101/",
        "SITE_URL": "http://127.0.0.1:8100/",
    }.items():
        monkeypatch.setenv(name, value)
    for name in ("config.settings.pirx", "config.settings.hosted"):
        sys.modules.pop(name, None)
    pirx = importlib.import_module("config.settings.pirx")
    assert pirx.DATABASES["default"]["NAME"] == "artysci"


def test_e2e_session_guard(home, settings):
    from tests.e2e.conftest import check_not_dev_instance_database

    settings.DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "HOST": "127.0.0.1",
            "PORT": "54320",
            "NAME": "artysci",
        }
    }
    with pytest.raises(guard.DevInstanceDatabaseError):
        check_not_dev_instance_database()
    settings.DATABASES["default"]["NAME"] = "artysci_local"
    check_not_dev_instance_database()
