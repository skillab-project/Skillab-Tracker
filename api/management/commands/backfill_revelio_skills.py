from pathlib import Path

from django.core.management.base import BaseCommand

from api.tasks.revelio_skills import backfill_revelio_skills


class Command(BaseCommand):
    help = "Backfill ESCO skills for already imported Revelio profiles from the database."

    def add_arguments(self, parser):
        parser.add_argument(
            "--batch-size",
            type=int,
            default=1000,
            help="Number of Revelio profiles to process per batch.",
        )
        parser.add_argument(
            "--limit",
            type=int,
            default=None,
            help="Optional profile limit for partial runs.",
        )
        parser.add_argument(
            "--checkpoint-file",
            type=str,
            default=None,
            help="Optional checkpoint file used to persist resume state between runs.",
        )
        parser.add_argument(
            "--resume",
            action="store_true",
            help="Resume from the checkpoint file instead of starting a new run.",
        )

    def handle(self, *args, **options):
        checkpoint_file = options["checkpoint_file"]
        if checkpoint_file is not None:
            checkpoint_file = Path(checkpoint_file)

        result = backfill_revelio_skills(
            batch_size=options["batch_size"],
            limit=options["limit"],
            checkpoint_file=checkpoint_file,
            resume=options["resume"],
        )

        self.stdout.write(
            self.style.SUCCESS(
                "Backfilled Revelio skills. "
                f"processed_profiles={result['processed_profiles']} "
                f"skill_links_attempted={result['skill_links_attempted']}"
            )
        )
