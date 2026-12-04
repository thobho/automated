"""The profile generator's registered components (US-2.5A, D5, D13): instructions, JSON Schema
and the validator slot, all v0.2. Imported by `ProfilesConfig.ready()`.

Changing a file below without bumping its version fails the registry test (`components.json`).
After a bump: `uv run python manage.py generator_manifest --write`.
"""

from apps.quality.registry import Component, registry

PROFILE_VERSION = "0.2"

# v0.3 adds the repair task (US-2.5C), v0.4 the one-section task (US-2.6); the schema stays v0.2.
INSTRUCTIONS_VERSION = "0.5"  # v0.5: catalog examples (opinia-ucznia, liczby, szacunek)
INSTRUCTIONS = registry.register(
    Component(
        "instructions",
        "profile_draft",
        INSTRUCTIONS_VERSION,
        files=("apps/profiles/prompts/profile_instructions.md",),
    )
)
SCHEMA = registry.register(
    Component("schema", "profile", PROFILE_VERSION, files=("apps/quality/schemas/profile.json",))
)
# Schema check plus the hard-rule validator (US-2.5B). Its own version: v0.1 is the first
# validator with hard rules; the 0.2 entry of the schema-only file stays in the manifest.
# v0.5: RULE_PUPIL catches plural pupils and "klasa 3" again, RULE_HEDGE wants the source's hedge;
# v0.4: RULE_PUPIL spares adult and institution authors; v0.3: RULE_PUPIL, RULE_HEDGE (soft).
VALIDATOR_VERSION = "0.5"
VALIDATOR = registry.register(
    Component(
        "validator",
        "profile_checks",
        VALIDATOR_VERSION,
        files=("apps/profiles/validation.py", "apps/profiles/validator.py"),
    )
)

COMPONENTS = (INSTRUCTIONS, SCHEMA, VALIDATOR)

# The public page template (US-11.4): its files and the page stylesheets. Recorded with every
# generation, but not part of `COMPONENTS` and so not of the generator bundle hash: it does not
# change the profile text (its pages are measured by the T44 workflow on every template PR).
_TEMPLATE_DIR = "apps/profiles/templates/profiles/"
TEMPLATE_VERSION = "0.1"
TEMPLATE = registry.register(
    Component(
        "template",
        "profile_page",
        TEMPLATE_VERSION,
        files=(
            *(
                _TEMPLATE_DIR + name
                for name in (
                    "page.html",
                    "_start.html",
                    "_facts.html",
                    "_about.html",
                    "_schools.html",
                    "_offer.html",
                    "_offer_card.html",
                    "_videos.html",
                    "_photos.html",
                    "_faq.html",
                    "_inquiry.html",
                    "_theme_switch.html",
                )
            ),
            "static/profiles/page.css",
            "static/profiles/themes.css",
            "static/profiles/page.js",
        ),
    )
)
RECORDED_COMPONENTS = (*COMPONENTS, TEMPLATE)  # what a generation records
