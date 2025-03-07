from django.core.management.base import BaseCommand
from django.contrib.auth.models import User
from django_q.models import Schedule
from django.conf import settings

from api.tasks._helpers import DatabaseDict
from api.tasks.skills import insert_skills
from api.tasks.occupations import insert_occupations
from api.models import EscoSkill, IscoOccupation


# Depends on available memory and task. Some tags have longer texts -> more embeddings -> more memory
BATCH_SIZE = 100


class Command(BaseCommand):
    help = """
    This command initializes the database.
    * It creates the admin account using the environment variables.
    * It creates the initial skills.
    * It creates the initial occupations.
    * It schedules all the tasks to a default schedule.
    * It resets some key-value pairs to their default values.

    This script is idempotent, so it can be run multiple times without any issues.
    """

    def create_schedule(self, name, func, schedule_type):
        if not Schedule.objects.filter(name=name).exists():
            s = Schedule.objects.create(
                name=name,
                func=func,
                schedule_type=schedule_type,
            )
            s.next_run = s.calculate_next_run()
            s.save()

    def handle(self, *args, **options):
        database_dict = DatabaseDict()
        username = settings.CONFIG["DB_USER"]
        password = settings.CONFIG["DB_PASSWORD"]

        if not User.objects.filter(username=username).exists():
            User.objects.create_superuser(username=username, password=password)

        if EscoSkill.objects.count() == 0:
            insert_skills()

        if IscoOccupation.objects.count() == 0:
            insert_occupations()

        self.create_schedule(
            "Udacity from Selenium", "api.tasks.udacity.get_courses", Schedule.WEEKLY
        )
        self.create_schedule(
            "ArXiv from Kaggle", "api.tasks.arxiv.get_arxiv_papers", Schedule.MONTHLY
        )
        self.create_schedule(
            "EUR LEX from Soap API",
            "api.tasks.eur_lex.get_eur_lex_data",
            Schedule.WEEKLY,
        )
        self.create_schedule(
            "CORDIS FP7 from Cordis bulk csv",
            "api.tasks.fp7_cordis.get_fp7_data",
            Schedule.MONTHLY,
        )
        self.create_schedule(
            "CORDIS H2020 from Cordis bulk csv",
            "api.tasks.horizon_cordis.get_h2020_data",
            Schedule.MONTHLY,
        )
        self.create_schedule(
            "ILO from scraper", "api.tasks.ilo.get_publications", Schedule.WEEKLY
        )
        self.create_schedule(
            "LinkedIn from linkedin-api (scraping)",
            "api.tasks.linkedin.get_jobs",
            Schedule.HOURLY,
        )
        self.create_schedule(
            "StackExchange using api", "api.tasks.stack.get_profiles", Schedule.DAILY
        )
        self.create_schedule(
            "Udemy using api", "api.tasks.udemy.get_almost_all_courses", Schedule.WEEKLY
        )
        self.create_schedule(
            "Kariera using scraper", "api.tasks.kariera.insert_jobs", Schedule.WEEKLY
        )
        self.create_schedule(
            "Jobbland using scraper", "api.tasks.jobbland.insert_jobs", Schedule.WEEKLY
        )

        database_dict["CORDIS_BATCH_SIZE"] = BATCH_SIZE
        database_dict["ARXIV_CHUNK_SIZE"] = BATCH_SIZE
        # better keep it low bcs of summarization
        database_dict["EUR_LEX_BATCH_SIZE"] = BATCH_SIZE
        database_dict["LINKEDIN_LIMIT"] = 150
        database_dict["LINKEDIN_LISTED_LAST_SECONDS"] = 3600
        database_dict["STACK_BATCH_SIZE"] = BATCH_SIZE
        database_dict["STACK_BATCHES_PER_CALL"] = 3
        database_dict["UDEMY_BATCH_SIZE"] = BATCH_SIZE
