from django.core.management.base import BaseCommand, CommandError

from api.tasks.eur_lex import (
    ARBITRARY_OLD,
    backfill_eur_lex_eurovoc_descriptors,
)


class Command(BaseCommand):
    help = (
        "Backfill LawPolicy.eurovoc_descriptors for existing EUR-Lex policies "
        "using EUR-Lex EuroVoc metadata."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--from-date",
            default=ARBITRARY_OLD,
            help="Minimum EUR-Lex document date in dd/mm/yyyy format.",
        )
        parser.add_argument(
            "--start-page",
            type=int,
            default=1,
            help="EUR-Lex result page to start from.",
        )
        parser.add_argument(
            "--page-size",
            type=int,
            default=100,
            help="EUR-Lex page size.",
        )
        parser.add_argument(
            "--limit-pages",
            type=int,
            default=None,
            help="Optional number of EUR-Lex pages to process for partial runs.",
        )
        parser.add_argument(
            "--refresh-existing",
            action="store_true",
            help="Rewrite rows that already have eurovoc_descriptors.",
        )
        parser.add_argument(
            "--sleep-seconds",
            type=float,
            default=0,
            help="Optional delay between EUR-Lex page requests.",
        )

    def handle(self, *args, **options):
        if options["start_page"] < 1:
            raise CommandError("--start-page must be >= 1.")
        if options["page_size"] < 1:
            raise CommandError("--page-size must be >= 1.")
        if options["limit_pages"] is not None and options["limit_pages"] < 1:
            raise CommandError("--limit-pages must be >= 1 when provided.")
        if options["sleep_seconds"] < 0:
            raise CommandError("--sleep-seconds must be >= 0.")

        result = backfill_eur_lex_eurovoc_descriptors(
            from_date=options["from_date"],
            start_page=options["start_page"],
            page_size=options["page_size"],
            limit_pages=options["limit_pages"],
            refresh_existing=options["refresh_existing"],
            sleep_seconds=options["sleep_seconds"],
        )

        self.stdout.write(
            self.style.SUCCESS(
                "Backfilled EUR-Lex EuroVoc descriptors. "
                f"completed={result['completed']} "
                f"last_page={result['last_page']} "
                f"pages_seen={result['pages_seen']} "
                f"policies_seen={result['policies_seen']} "
                f"policies_updated={result['policies_updated']} "
                f"policies_with_descriptors={result['policies_with_descriptors']}"
            )
        )
