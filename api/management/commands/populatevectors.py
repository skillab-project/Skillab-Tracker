from typing import Type

from django.contrib.postgres.search import SearchVector
from django.core.management.base import BaseCommand
from django.db import models

from api.models import (
    Job,
    Project,
    Organization,
    Article,
    Course,
    Profile,
    LawPolicy,
    LawPublication,
)


class Command(BaseCommand):
    help = """
    This command populates all the search vectors of the database.
    Useful when runned the migration that creates the search vectors with existing data. 
    """

    def handle_vector_update(self, model: Type[models.Model]):
        model.objects.update(
            search_vector=SearchVector(*model._meta.triggers[0].document_fields)
        )

    def handle(self, *args, **options):
        self.handle_vector_update(Job)
        self.handle_vector_update(Project)
        self.handle_vector_update(Organization)
        self.handle_vector_update(Article)
        self.handle_vector_update(Course)
        self.handle_vector_update(Profile)
        self.handle_vector_update(LawPolicy)
        self.handle_vector_update(LawPublication)
