from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from api.tasks.revelio import import_profiles


class Command(BaseCommand):
    help = "Import Revelio profiles into the tracker with upsert on (source, source_id)."

    def add_arguments(self, parser):
        parser.add_argument("file_path", type=str, help="Path to the Revelio JSON file.")
        parser.add_argument(
            "--batch-size",
            type=int,
            default=1000,
            help="Number of rows to upsert per batch.",
        )
        parser.add_argument(
            "--limit",
            type=int,
            default=None,
            help="Optional row limit for dry runs or partial imports.",
        )
        parser.add_argument(
            "--start-at",
            type=int,
            default=0,
            help="Skip this many rows from the start of the Revelio file before importing.",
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
            "--skip-current-on-resume",
            action="store_true",
            help="When resuming from a checkpoint, skip the current row and continue from the next one.",
        )
        parser.add_argument(
            "--extract-skills",
            action="store_true",
            help="Also extract ESCO skills from content for each imported batch.",
        )

    def handle(self, *args, **options):
        file_path = Path(options["file_path"])
        if not file_path.exists():
            raise CommandError(f"File not found: {file_path}")

        result = import_profiles(
            file_path=file_path,
            batch_size=options["batch_size"],
            limit=options["limit"],
            start_at=options["start_at"],
            checkpoint_file=options["checkpoint_file"],
            resume=options["resume"],
            skip_current_on_resume=options["skip_current_on_resume"],
            extract_skills=options["extract_skills"],
        )

        self.stdout.write(
            self.style.SUCCESS(
                "Imported Revelio profiles. "
                f"processed={result['processed']} skipped={result['skipped']}"
            )
        )
