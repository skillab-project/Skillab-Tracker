from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from api.tasks.eures import backfill_eures_upload_dates


class Command(BaseCommand):
    help = (
        "Backfill Job.upload_date for already imported EURES jobs by mapping "
        "updateDate from the parquet file to jobs via euresId/source_id."
    )

    def add_arguments(self, parser):
        parser.add_argument("file_path", type=str, help="Path to the EURES parquet file.")
        parser.add_argument(
            "--batch-size",
            type=int,
            default=1000,
            help="Number of parquet rows to process per batch.",
        )
        parser.add_argument(
            "--limit",
            type=int,
            default=None,
            help="Optional row limit for partial runs.",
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

        result = backfill_eures_upload_dates(
            file_path=file_path,
            batch_size=options["batch_size"],
            limit=options["limit"],
            checkpoint_file=options["checkpoint_file"],
            resume=options["resume"],
        )

        self.stdout.write(
            self.style.SUCCESS(
                "Backfilled EURES upload dates. "
                f"seen={result['seen']} "
                f"updated_jobs={result['updated_jobs']} "
                f"jobs_with_update_date={result['jobs_with_update_date']}"
            )
        )
