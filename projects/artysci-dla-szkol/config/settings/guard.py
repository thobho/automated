"""Keeps local and test runs out of the pirx dev instance's database (T79, #285).

Builders run the app and the browser tests on pirx, next to the dev instance. If both used one
database, test users would end up in the dev catalog. `config.settings.dev` and `.test` call
`refuse_dev_instance_database()`; `config.settings.pirx` does not.
"""

import os
from pathlib import Path
from urllib.parse import urlsplit

PIRX_ENV_RELATIVE = Path(".config") / "artysci-dla-szkol" / "pirx.env"
LOCAL_DATABASE = "artysci_local"
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "[::1]", ""}


class DevInstanceDatabaseError(RuntimeError):
    """Local or test settings point at the database of the pirx dev instance."""


def pirx_env_path() -> Path:
    return Path(os.path.expanduser("~")) / PIRX_ENV_RELATIVE


def dev_instance_url() -> str | None:
    """`DATABASE_URL` from the dev instance's env file, or None when the file or key is missing."""
    try:
        text = pirx_env_path().read_text(encoding="utf-8")
    except OSError:
        return None
    url = None
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        if line.startswith("DATABASE_URL="):
            url = line.split("=", 1)[1].strip().strip("'\"")
    return url or None


def _identity(url: str) -> tuple[str, int, str] | None:
    """(host, port, database) of a PostgreSQL URL; None for anything else (SQLite, bad port)."""
    parts = urlsplit(url)
    if not parts.scheme.startswith(("postgres", "pgsql")):
        return None
    try:
        port = parts.port or 5432
    except ValueError:
        return None
    host = (parts.hostname or "").lower()
    if host in _LOCAL_HOSTS:
        host = "127.0.0.1"
    return host, port, parts.path.lstrip("/")


def same_database(url_a: str, url_b: str) -> bool:
    """Same host (loopback names equal), port and database name; credentials do not matter."""
    identity = _identity(url_a)
    return identity is not None and identity == _identity(url_b)


def refuse_dev_instance_database(url: str) -> None:
    """Raise `DevInstanceDatabaseError` when `url` is the dev instance's database."""
    dev_url = dev_instance_url()
    if dev_url and same_database(url, dev_url):
        raise DevInstanceDatabaseError(
            "Refusing to start: this run would use the pirx dev instance's database.\n"
            f"  configured DATABASE_URL: {_hide_password(url)}\n"
            f"  dev instance ({pirx_env_path()}): {_hide_password(dev_url)}\n"
            f"Fix: `unset DATABASE_URL` (local runs default to the '{LOCAL_DATABASE}' database), "
            f"or point DATABASE_URL at '{LOCAL_DATABASE}'."
        )


def _hide_password(url: str) -> str:
    parts = urlsplit(url)
    if parts.password is None:
        return url
    return url.replace(f":{parts.password}@", ":***@", 1)
