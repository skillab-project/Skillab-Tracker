from django.core.management.base import BaseCommand
from django.contrib.auth.models import User
from django_q.models import Schedule
from django.conf import settings

from api.tasks.skills import insert_skills
from api.models import EscoSkill


class Command(BaseCommand):
    help = "This command runs all the tasks to populate the database and then creates a dump."

    def handle(self, *args, **options):
        pass
