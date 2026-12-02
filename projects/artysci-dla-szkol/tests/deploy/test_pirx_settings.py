import json
import os
import subprocess
import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[2]

ENV = {
    "DJANGO_SETTINGS_MODULE": "config.settings.pirx",
    "DJANGO_SECRET_KEY": "x" * 60,
    "DJANGO_ALLOWED_HOSTS": "192.168.68.62,localhost",
    "DATABASE_URL": "postgres://u:p@127.0.0.1:1/db",
    "MEDIA_PUBLIC_BASE_URL": "http://192.168.68.62:8101/",
    "DJANGO_STATIC_ROOT": "/tmp/static-test",  # noqa: S108
}

SCRIPT = """
import json
import django
from django.conf import settings
django.setup()
from django.urls import resolve
print(json.dumps({
    "session_secure": settings.SESSION_COOKIE_SECURE,
    "csrf_secure": settings.CSRF_COOKIE_SECURE,
    "session_name": settings.SESSION_COOKIE_NAME,
    "redirect": settings.SECURE_SSL_REDIRECT,
    "hsts": settings.SECURE_HSTS_SECONDS,
    "hosts": settings.ALLOWED_HOSTS,
    "debug": settings.DEBUG,
    "site_url": settings.SITE_URL,
    "demo_data": settings.DEMO_DATA_ENABLED,
    "static_view": resolve("/static/css/x.css").func.__name__,
}))
"""

PROD_ENV = {
    **ENV,
    "DJANGO_SETTINGS_MODULE": "config.settings.prod",
    "SITE_URL": "https://artysci.example.invalid",
}

DEMO_SCRIPT = """
import json
import django
from django.conf import settings
django.setup()
print(json.dumps({"demo_data": settings.DEMO_DATA_ENABLED}))
"""


def _clean_env():
    return {
        k: v for k, v in os.environ.items() if not k.startswith(("DJANGO_", "DATABASE_", "SITE_"))
    }


def _run(extra_env):
    env = _clean_env()
    env.update(ENV)
    env.update(extra_env)
    return subprocess.run(  # noqa: S603
        [sys.executable, "-c", SCRIPT], cwd=PROJECT, env=env, capture_output=True, text=True
    )


def test_pirx_is_prod_without_tls_only_bits():
    result = _run({})
    assert result.returncode == 0, result.stderr
    data = json.loads(result.stdout.strip().splitlines()[-1])
    assert data["session_secure"] is False
    assert data["csrf_secure"] is False
    assert not data["session_name"].startswith("__Host-")
    assert data["redirect"] is False
    assert data["hsts"] == 0
    assert data["hosts"] == ["192.168.68.62", "localhost"]
    assert data["debug"] is False
    assert data["static_view"] == "serve"


def test_pirx_site_url_defaults_to_the_lan_address_and_env_wins():
    """An env file from before SITE_URL existed must still deploy."""
    for extra, expected in (
        ({}, "http://192.168.68.62:8100"),
        ({"SITE_URL": "http://pirx.example/"}, "http://pirx.example"),
    ):
        result = _run(extra)
        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout.strip().splitlines()[-1])["site_url"] == expected
    assert _run({"SITE_URL": " "}).returncode != 0  # set but empty: fail fast


def test_demo_data_is_on_pirx_and_off_in_prod():
    pirx = _run({})
    assert json.loads(pirx.stdout.strip().splitlines()[-1])["demo_data"] is True
    env = _clean_env()
    env.update(PROD_ENV)
    prod = subprocess.run(  # noqa: S603
        [sys.executable, "-c", DEMO_SCRIPT],
        cwd=PROJECT,
        env=env,
        capture_output=True,
        text=True,
    )
    assert prod.returncode == 0, prod.stderr
    assert json.loads(prod.stdout.strip().splitlines()[-1])["demo_data"] is False


def test_prod_seed_refuses_before_creating_anything():
    env = _clean_env()
    env.update(PROD_ENV)
    result = subprocess.run(  # noqa: S603
        [sys.executable, "manage.py", "seed", "--skip-checks"],
        cwd=PROJECT,
        env=env,
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0
    assert "DEMO_DATA_ENABLED" in result.stderr


def test_pirx_still_requires_the_secret_key():
    env = {"DJANGO_SECRET_KEY": ""}
    result = _run(env)
    assert result.returncode != 0
