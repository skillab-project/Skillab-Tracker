from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from api.tasks.nace_sectors import TARGETS, backfill_nace_sectors


class Command(BaseCommand):
    help = (
        "Backfill NACE sector links for jobs and profiles from an ESCO occupation "
        "URI to NACE sector mapping Excel file."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "file_path",
            type=str,
            help="Path to the ESCO-to-NACE mapping .xlsx file.",
        )
        parser.add_argument(
            "--target",
            choices=sorted(TARGETS),
            default="all",
            help="Which records to backfill.",
        )
        parser.add_argument(
            "--batch-size",
            type=int,
            default=1000,
            help="Number of source rows to process per batch.",
        )
        parser.add_argument(
            "--limit",
            type=int,
            default=None,
            help="Optional source-row limit for partial runs.",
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
        file_path = Path(options["file_path"])
        if not file_path.exists():
            raise CommandError(f"File not found: {file_path}")

        result = backfill_nace_sectors(
            file_path=file_path,
            target=options["target"],
            batch_size=options["batch_size"],
            limit=options["limit"],
            checkpoint_file=options["checkpoint_file"],
            resume=options["resume"],
        )

        self.stdout.write(
            self.style.SUCCESS(
                "Backfilled NACE sectors. "
                f"target={options['target']} "
                f"phase={result['phase']} "
                f"completed={result['completed']} "
                f"upserted_sectors={result['upserted_sectors']} "
                f"seen_job_occupations={result['seen_job_occupations']} "
                f"seen_profiles={result['seen_profiles']} "
                f"job_sector_links={result['job_sector_links']} "
                f"profile_sector_links={result['profile_sector_links']}"
            )
        )
