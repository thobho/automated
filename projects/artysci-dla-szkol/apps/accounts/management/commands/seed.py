from django.core.management.base import BaseCommand

from apps.accounts import services
from apps.artists import services as artist_services
from apps.artists.models import Offer
from apps.inquiries import services as inquiry_services
from apps.institutions import services as institution_services
from apps.trust import services as trust_services


class Command(BaseCommand):
    help = "Load synthetic demo data (safe to run repeatedly)."

    def handle(self, *args, **options):
        created = services.seed_users()
        documents = trust_services.seed_placeholders()
        rspo = institution_services.seed_rspo()
        artists = artist_services.seed_artists()
        members = institution_services.seed_members()
        inquiries = inquiry_services.seed_inquiries()
        self.stdout.write(
            f"seed: created {created['artists']} artists, {created['institutions']} institutions, "
            f"{documents} placeholder legal documents, {rspo} synthetic RSPO entries, "
            f"{artists} artist profiles, {members} institution members, {inquiries} inquiries "
            f"({Offer.objects.count()} offers in total)"
        )
