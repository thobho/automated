"""Local development: DEBUG on, PostgreSQL (no SQLite fallback here).

Values come from the environment; a `.env` file in the project folder is read if present.
"""

from .base import *  # noqa: F403
from .base import BASE_DIR, DATABASE_CONN_MAX_AGE
from .env import env
from .guard import refuse_dev_instance_database

env.read_env(BASE_DIR / ".env")

DEBUG = env.bool("DJANGO_DEBUG", default=True)
SECRET_KEY = env.str("DJANGO_SECRET_KEY", default="dev-only-insecure-key-do-not-use-in-prod")
ALLOWED_HOSTS = env.list("DJANGO_ALLOWED_HOSTS", default=["localhost", "127.0.0.1", "[::1]"])

# Local runs use their own database, never `artysci` (the pirx dev instance's, T79).
DATABASE_URL = env.str(
    "DATABASE_URL", default="postgres://artysci:artysci@127.0.0.1:54320/artysci_local"
)
refuse_dev_instance_database(DATABASE_URL)
DATABASES = {"default": env.db_url_config(DATABASE_URL)}
DATABASES["default"]["CONN_MAX_AGE"] = DATABASE_CONN_MAX_AGE

EMAIL_BACKEND = env.str(
    "DJANGO_EMAIL_BACKEND", default="django.core.mail.backends.console.EmailBackend"
)
# base.py read these before .env was loaded; read them again so .env works without `make`.
EMAIL_HOST = env.str("EMAIL_HOST", default="localhost")
EMAIL_PORT = env.int("EMAIL_PORT", default=25)
# Test-only loopback hatch of the website import (base.py); dev may set it in .env.
SAFE_FETCH_ALLOW_LOOPBACK = env.bool("SAFE_FETCH_ALLOW_LOOPBACK", default=False)

# The quality lab (synthetic test set, US-11.2) is on in development.
QUALITY_LAB_ENABLED = env.bool("QUALITY_LAB_ENABLED", default=True)
# Synthetic demo data for `manage.py seed` (E12/US-12.7) is on in development.
DEMO_DATA_ENABLED = env.bool("DEMO_DATA_ENABLED", default=True)
