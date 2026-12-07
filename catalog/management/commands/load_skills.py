from django.core.management.base import BaseCommand

from catalog.taxonomy import load_official_skills


class Command(BaseCommand):
    help = "Import or refresh the official skill graph from skills.json (idempotent)."

    def handle(self, *args, **options):
        count = load_official_skills()
        self.stdout.write(self.style.SUCCESS(f"Loaded {count} official skills."))
