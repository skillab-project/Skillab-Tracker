from django.core.management.base import BaseCommand
from django.contrib.auth.models import User
from django_q.models import Schedule
from django.conf import settings

from api.tasks._helpers import DatabaseDict
from api.tasks.skills import insert_skills
from api.models import EscoSkill


# Depends on available memory and task. Some tags have longer texts -> more embeddings -> more memory
BATCH_SIZE = 100


class Command(BaseCommand):
    help = """
    This command initializes the database.
    * It creates the admin account using the environment variables.
    * It creates the initial skills.
    * It schedules all the tasks to a default schedule.
    * It resets some key-value pairs to their default values.

    This script is idempotent, so it can be run multiple times without any issues.
    """

    def handle(self, *args, **options):
        database_dict = DatabaseDict()
        username = settings.CONFIG["DB_USER"]
        password = settings.CONFIG["DB_PASSWORD"]

        if not User.objects.filter(username=username).exists():
            User.objects.create_superuser(username, password)

        if EscoSkill.objects.count() == 0:
            insert_skills()

        if Schedule.objects.count() == 0:
            Schedule.objects.create(
                name="ArXiv from Kaggle",
                func="api.tasks.arxiv.get_arxiv_papers",
                schedule_type=Schedule.MONTHLY,
            )

            Schedule.objects.create(
                name="EUR LEX from Soap API",
                func="api.tasks.eur_lex.get_eur_lex_data",
                schedule_type=Schedule.WEEKLY,
            )

            Schedule.objects.create(
                name="CORDIS FP7 from Cordis bulk csv",
                func="api.tasks.fp7_cordis.get_fp7_data",
                schedule_type=Schedule.MONTHLY,
            )

            Schedule.objects.create(
                name="CORDIS H2020 from Cordis bulk csv",
                func="api.tasks.horizon_cordis.get_h2020_data",
                schedule_type=Schedule.MONTHLY,
            )

            Schedule.objects.create(
                name="ILO from scraper",
                func="api.tasks.ilo.get_publications",
                schedule_type=Schedule.WEEKLY,
            )

            Schedule.objects.create(
                name="LinkedIn from linkedin-api (scraping)",
                func="api.tasks.linkedin.get_jobs",
                schedule_type=Schedule.HOURLY,
            )

            Schedule.objects.create(
                name="Udemy using api",
                func="api.tasks.stack.get_profiles",
                schedule_type=Schedule.DAILY,
            )

            Schedule.objects.create(
                name="Stack Exchange from data explorer (selenium)",
                func="api.tasks.stack.get_profiles",
                schedule_type=Schedule.DAILY,
            )

            Schedule.objects.create(
                name="Udemy using api",
                func="api.tasks.udemy.get_almost_all_courses",
                schedule_type=Schedule.WEEKLY,
            )

        database_dict["CORDIS_BATCH_SIZE"] = BATCH_SIZE
        database_dict["ARXIV_CHUNK_SIZE"] = BATCH_SIZE
        # better keep it low bcs of summarization
        database_dict["EUR_LEX_BATCH_SIZE"] = BATCH_SIZE
        database_dict["LINKEDIN_LIMIT"] = 150
        database_dict["LINKEDIN_LISTED_LAST_SECONDS"] = 3600
        database_dict["STACK_BATCH_SIZE"] = BATCH_SIZE
        database_dict["STACK_BATCHES_PER_CALL"] = 5
        database_dict["UDEMY_BATCH_SIZE"] = BATCH_SIZE
