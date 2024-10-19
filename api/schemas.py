from typing import List

from ninja import ModelSchema, FilterSchema
from ninja.schema import Field
from django.db.models import Q

from api.models import EscoSkill


class EscoSkillSchema(ModelSchema):
    class Meta:
        model = EscoSkill
        fields = "__all__"


class EscoSkillFilter(FilterSchema):
    keyword: str = Field(
        None,
        q=[
            "label__icontains",
            "alternative_labels__icontains",
            "description__icontains",
        ],
        description="A keyword that must be included in skill's label, alternative labels or description",
    )

    ancestors: List[str] = Field(
        None,
        description="A list of ancestor IDs that must be included in skill's knowledge, language, skill or traversal ancestors",
    )

    children: List[str] = Field(
        None,
        description="A list of children IDs that must be included in skill's children",
    )

    min_knowledge_level: int = Field(
        None,
        q="knowledge_levels__0__gte",
        description="All knowledge path levels must be greater than or equal to this value",
    )
    max_knowledge_level: int = Field(
        None,
        q="knowledge_levels__-1__lte",
        description="All knowledge path levels must be less than or equal to this value",
    )

    def filter_ancestors(self, value: List[str]) -> Q:
        if not value:
            return Q()

        # See https://github.com/vitalik/django-ninja/issues/1289
        values = value[0].split(",")

        q = Q()
        for value in values:
            q &= (
                Q(knowledge_ancestors__icontains=value)
                | Q(language_ancestors__icontains=value)
                | Q(skill_ancestors__icontains=value)
                | Q(traversal_ancestors__icontains=value)
            )

        return q

    def filter_children(self, value: List[str]) -> Q:
        if not value:
            return Q()

        # See https://github.com/vitalik/django-ninja/issues/1289
        values = value[0].split(",")

        q = Q()
        for value in values:
            q &= Q(children__icontains=value)
        return q
