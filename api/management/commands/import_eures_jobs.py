from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from api.tasks.eures import import_eures_jobs


class Command(BaseCommand):
    help = (
        "Import EURES jobs from a parquet file into the tracker with direct "
        "skills/occupations mapping and skill-extraction fallback only for jobs "
        "without source-provided skills."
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
            "--no-skill-fallback",
            action="store_true",
            help="Disable skill extraction fallback for jobs with empty source skills.",
        )

    def handle(self, *args, **options):
        file_path = Path(options["file_path"])
        if not file_path.exists():
            raise CommandError(f"File not found: {file_path}")

        result = import_eures_jobs(
            file_path=file_path,
            batch_size=options["batch_size"],
            limit=options["limit"],
            checkpoint_file=options["checkpoint_file"],
            resume=options["resume"],
            extract_missing_skills=not options["no_skill_fallback"],
        )

        self.stdout.write(
            self.style.SUCCESS(
                "Imported EURES jobs. "
                f"seen={result['seen']} "
                f"processed={result['processed']} "
                f"skill_links_attempted={result['skill_links_attempted']} "
                f"occupation_links_attempted={result['occupation_links_attempted']}"
            )
        )
