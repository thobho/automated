"""One-off cleanup of test leftovers in a shared dev database (T79, #285).

Browser tests and load tests that ran against the dev instance's database left users such as
``e2e-inbox-ab12@example.invalid`` with published artists. `purge_test_data()` removes exactly the
accounts that match the test-only address patterns, with their artists, catalog rows, pages,
inquiries and stored files, and then rebuilds the catalog. Seed (``artystaNN``, ``szkolaNN``),
demo (``demoNN``), test-set (``testset-*``) and admin accounts never match, and are also excluded
explicitly as a second line of defence.
"""

import logging
from dataclasses import dataclass, field

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import ProtectedError, Q

DOMAIN = r"@example\.invalid$"
# Test-only patterns used in tests/e2e/ (e2e-*), the limit and rate tests (limit*, nNN) and the
# catalog load test (fake-*; deleted through catalog.fake).
PURGE_PATTERNS = (
    rf"^e2e-.+{DOMAIN}",
    rf"^limit.*{DOMAIN}",
    rf"^n[0-9]+{DOMAIN}",
)
FAKE_PREFIX = "fake-"
PROTECTED_PATTERNS = (
    rf"^artysta[0-9]+{DOMAIN}",
    rf"^szkola[0-9]+{DOMAIN}",
    rf"^demo[0-9]+{DOMAIN}",
    rf"^testset-.+{DOMAIN}",
    r"^admin@",
)
MAX_PROTECT_ROUNDS = 20

logger = logging.getLogger(__name__)


@dataclass
class PurgeReport:
    users: int = 0
    fake_users: int = 0
    artists: int = 0
    institutions: int = 0
    files: int = 0
    catalog_rows: int | None = None
    dry_run: bool = False
    emails: list[str] = field(default_factory=list)

    def lines(self) -> list[str]:
        verb = "Would delete" if self.dry_run else "Deleted"
        out = [
            f"{verb} {self.users} test users ({self.artists} with an artist page, "
            f"{self.institutions} institutions), {self.fake_users} fake users, "
            f"{self.files} stored files."
        ]
        if self.catalog_rows is not None:
            out.append(f"Catalog rebuilt: {self.catalog_rows} rows.")
        return out


def _protected_q() -> Q:
    q = Q()
    for pattern in PROTECTED_PATTERNS:
        q |= Q(email__iregex=pattern)
    return q


def leftover_users():
    """Users matching the purge patterns (not fake-*), minus the protected accounts."""
    q = Q()
    for pattern in PURGE_PATTERNS:
        q |= Q(email__iregex=pattern)
    return get_user_model().objects.filter(q).exclude(_protected_q())


def fake_users():
    from apps.catalog import fake

    users = get_user_model().objects.filter(
        email__startswith=fake.EMAIL_PREFIX, email__endswith=f"@{fake.EMAIL_DOMAIN}"
    )
    return users.exclude(_protected_q())


def _file_keys(user_ids) -> list[str]:
    from apps.artists.models import Material, Offer, VideoFrame

    keys: list[str] = []
    for material in Material.objects.filter(artist__user_id__in=user_ids):
        keys.extend(material.stored_keys())
    keys.extend(
        VideoFrame.objects.filter(material__artist__user_id__in=user_ids).values_list(
            "storage_key", flat=True
        )
    )
    keys.extend(
        Offer.objects.filter(artist__user_id__in=user_ids)
        .exclude(poster_key="")
        .values_list("poster_key", flat=True)
    )
    return [key for key in keys if key]


def _delete_resolving_protected(objects) -> None:
    """Delete rows; when a PROTECT relation blocks it (evidence rows such as acceptances,
    statements, inquiries of a test institution), delete those dependent rows first. Only rows
    that point at the doomed ones are ever removed."""
    for _round in range(MAX_PROTECT_ROUNDS):
        try:
            with transaction.atomic():
                objects.delete()
            return
        except ProtectedError as error:
            by_model: dict = {}
            for obj in error.protected_objects:
                by_model.setdefault(type(obj), []).append(obj.pk)
            for model, pks in by_model.items():
                _delete_resolving_protected(model._base_manager.filter(pk__in=pks))
    raise RuntimeError("test data is still protected after several rounds")


def purge_test_data(*, dry_run: bool = False) -> PurgeReport:
    """Delete the test accounts and everything they own; rebuild the catalog."""
    from apps.artists import materials
    from apps.artists.models import Artist
    from apps.catalog import fake, listing
    from apps.institutions.models import Institution, InstitutionMember

    report = PurgeReport(dry_run=dry_run)
    users = leftover_users()
    user_ids = list(users.values_list("pk", flat=True))
    report.users = len(user_ids)
    report.artists = Artist.objects.filter(user_id__in=user_ids).count()
    institution_ids = set(
        InstitutionMember.objects.filter(user_id__in=user_ids).values_list(
            "institution_id", flat=True
        )
    )
    keys = _file_keys(user_ids)
    report.files = len(keys)
    report.fake_users = fake_users().count()

    if dry_run:
        report.institutions = len(institution_ids)
        return report

    _delete_resolving_protected(get_user_model().objects.filter(pk__in=user_ids))
    # An institution is removed only when no account is left in it (a seed school keeps its own).
    empty = Institution.objects.filter(pk__in=institution_ids, members__isnull=True)
    report.institutions = empty.count()
    if report.institutions:
        empty_ids = list(empty.values_list("pk", flat=True))
        _delete_resolving_protected(Institution.objects.filter(pk__in=empty_ids))
    materials.delete_files(keys)
    if report.fake_users:
        fake.delete_fake_entries()
    report.catalog_rows = listing.rebuild_all()
    logger.info("test data purged", extra={"event": "purge_test_data", "users": report.users})
    return report
