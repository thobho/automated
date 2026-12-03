"""Automated tests. The only settings module with a SQLite fallback.

Set DATABASE_URL to run the suite against PostgreSQL (CI will do this).
"""

from .base import *  # noqa: F403
from .env import env
from .guard import refuse_dev_instance_database

DEBUG = False
SECRET_KEY = "test-only-insecure-key"
ALLOWED_HOSTS = ["testserver", "localhost", "127.0.0.1"]

DATABASE_URL = env.str("DATABASE_URL", default="sqlite://:memory:")
refuse_dev_instance_database(DATABASE_URL)
DATABASES = {"default": env.db_url_config(DATABASE_URL)}

if DATABASES["default"]["ENGINE"].endswith("sqlite3"):  # noqa: F405
    # Procrastinate's schema is PostgreSQL-only SQL; its tables are not built on SQLite.
    # Job tests use an in-memory connector there (see apps/core/tests/conftest.py).
    MIGRATION_MODULES = {"procrastinate": None}

# Fast hashing: tests create many users.
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"

# Tests never reach a real AI provider, whatever the environment says.
AI_CLIENT = "fake"
OPENROUTER_API_KEY = ""
AI_KILL_SWITCH = False

# Tests never reach a real scanner; the fake answers MALWARE_SCANNER_FAKE_RESULT.
MALWARE_SCANNER = "fake"
MALWARE_SCANNER_FAKE_RESULT = "clean"
CLAMD_HOST = ""
CLAMD_SOCKET = ""

# No service contact address in the footer: page tests assert that no "@" or e-mail at all is
# on a public page (artist contact data, D9). The footer tests set it themselves.
CONTACT_EMAIL = ""

# Tests of the quality lab (test set) run with it on; tests of the switch turn it off.
QUALITY_LAB_ENABLED = True
# `manage.py seed` and its demo artists run in tests; the refusal test turns this off.
DEMO_DATA_ENABLED = True
