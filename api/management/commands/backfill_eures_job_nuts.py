from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from api.tasks.eures import backfill_eures_job_nuts


class Command(BaseCommand):
    help = (
        "Backfill Job.nuts1/nuts2/nuts3 for already imported EURES jobs from "
        "exact profile_addresses regionCode values in the parquet file."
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
        parser.add_argument(
            "--replace-existing",
            action="store_true",
            help=(
                "Clear existing EURES NUTS values before rebuilding them. Cannot "
                "be used with --limit."
            ),
        )

    def handle(self, *args, **options):
        file_path = Path(options["file_path"])
        if not file_path.exists():
            raise CommandError(f"File not found: {file_path}")

        try:
            result = backfill_eures_job_nuts(
                file_path=file_path,
                batch_size=options["batch_size"],
                limit=options["limit"],
                checkpoint_file=options["checkpoint_file"],
                resume=options["resume"],
                replace_existing=options["replace_existing"],
            )
        except ValueError as exc:
            raise CommandError(str(exc)) from exc

        self.stdout.write(
            self.style.SUCCESS(
                "Backfilled EURES job NUTS. "
                f"seen={result['seen']} "
                f"updated_jobs={result['updated_jobs']} "
                f"jobs_with_nuts={result['jobs_with_nuts']} "
                f"cleared_jobs={result['cleared_jobs']} "
                f"replace_existing={options['replace_existing']}"
            )
        )
