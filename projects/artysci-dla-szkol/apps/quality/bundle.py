"""The generator version (US-11.4, D13, D14): one hash over what decides the profile text.

The bundle is the generator `COMPONENTS` (instructions, schema, validator: name, version and
content hash) and the pinned default `AI_MODEL` read from `config/settings/base.py` (an env
variable on a server does not change it). The public page template is a registered component,
but not part of the bundle: it does not change the profile text.

`bundle()` hashes the working tree; `bundle(ref="origin/main")` hashes the same declared files as
they are in a git ref (`git show`), which is how `gate_check` finds the base version without a
second checkout. The component list and file paths are those of the current code.
"""

import hashlib
import re
import subprocess
from pathlib import Path

from django.conf import settings

from apps.profiles.generator_components import COMPONENTS

SETTINGS_FILE = "config/settings/base.py"
_MODEL_RE = re.compile(
    r"""^AI_MODEL\s*=\s*env\.str\(\s*["']AI_MODEL["']\s*,\s*default=["']([^"']+)["']""", re.M
)
MISSING_FILE = b"\0missing"  # hashed in place of a file that does not exist in the ref


class BundleError(Exception):
    pass


def default_ai_model(settings_text: str) -> str:
    match = _MODEL_RE.search(settings_text)
    if not match:
        raise BundleError(f'No `AI_MODEL = env.str("AI_MODEL", default=...)` in {SETTINGS_FILE}.')
    return match.group(1)


def _git(*args: str) -> bytes:
    try:
        return subprocess.run(  # noqa: S603
            ["git", "-C", str(settings.BASE_DIR), *args],  # noqa: S607
            check=True,
            capture_output=True,
        ).stdout
    except subprocess.CalledProcessError as exc:
        raise BundleError(f"git {' '.join(args)}: {exc.stderr.decode().strip()}") from None


def _ref_reader(ref: str):
    prefix = _git("rev-parse", "--show-prefix").decode().strip()
    _git("rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")

    def read(path: str) -> bytes:
        try:
            return _git("show", f"{ref}:{prefix}{path}")
        except BundleError:
            return MISSING_FILE

    return read


def bundle(ref: str | None = None) -> dict:
    """`{"hash", "ai_model", "components": [{key, version, content_hash}]}`."""
    if ref is None:

        def read(path: str) -> bytes:
            return (Path(settings.BASE_DIR) / path).read_bytes()
    else:
        read = _ref_reader(ref)
    model = default_ai_model(read(SETTINGS_FILE).decode("utf-8", "replace"))
    parts = [
        {"key": c.key, "version": c.version, "content_hash": c.hash_with(read)}
        for c in sorted(COMPONENTS, key=lambda c: c.key)
    ]
    digest = hashlib.sha256()
    for part in parts:
        digest.update(f"{part['key']}\0{part['version']}\0{part['content_hash']}\n".encode())
    digest.update(f"ai_model\0{model}\n".encode())
    return {"hash": digest.hexdigest(), "ai_model": model, "components": parts}
