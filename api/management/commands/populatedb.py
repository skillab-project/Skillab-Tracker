from django.core.management.base import BaseCommand

from api.tasks.arxiv import get_arxiv_papers
from api.tasks.eur_lex import get_eur_lex_data
from api.tasks.fp7_cordis import get_fp7_data
from api.tasks.horizon_cordis import get_h2020_data
from api.tasks.ilo_legacy import get_publications
from api.tasks.linkedin import get_jobs
from api.tasks.stack_selenium import get_profiles
from api.tasks.udemy import get_almost_all_courses
from api.tasks.kariera_kickstart import insert_jobs


class Command(BaseCommand):
    help = "This command runs all the tasks once to populate the database. It most likely will take an eternity to run."

    def handle(self, *args, **options):
        get_arxiv_papers()
        get_eur_lex_data()
        get_fp7_data()
        get_h2020_data()
        get_publications()
        get_jobs()
        get_profiles()
        get_almost_all_courses()
        insert_jobs()
