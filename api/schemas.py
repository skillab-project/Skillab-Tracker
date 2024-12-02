from typing import List
from datetime import date

from ninja import ModelSchema, FilterSchema
from ninja.schema import Field
from django.db.models import Q

from api.models import *


# ---------------------- Skills ----------------------
class EscoSkillSchema(ModelSchema):
    class Meta:
        model = EscoSkill
        fields = "__all__"


class EscoSkillFilter(FilterSchema):
    ids: List[str] = Field(
        None,
        q="id__in",
        description="A list of IDs that must included in the returned skills",
        example=[
            "http://data.europa.eu/esco/skill/ccd0a1d9-afda-43d9-b901-96344886e14d",
            "http://data.europa.eu/esco/skill/19a8293b-8e95-4de3-983f-77484079c389",
        ],
    )

    keywords: List[str] = Field(
        None,
        description="Keywords that must be included in skill's label, alternative labels or description",
        example=["programming"],
    )

    ancestors: List[str] = Field(
        None,
        description="A list of ancestor IDs that must be included in skill's knowledge, language, skill or traversal ancestors",
        example=[
            "http://data.europa.eu/esco/skill/335228d2-297d-4e0e-a6ee-bc6a8dc110d9"
        ],
    )

    children: List[str] = Field(
        None,
        q="children__contains",
        description="A list of children IDs that must be included in skill's children",
        example=[],
    )

    min_knowledge_level: int = Field(
        None,
        q="knowledge_levels__0__gte",
        description="All knowledge path levels must be greater than or equal to this value",
        example="",
    )
    max_knowledge_level: int = Field(
        None,
        q="knowledge_levels__-1__lte",
        description="All knowledge path levels must be less than or equal to this value",
        example="",
    )

    min_language_level: int = Field(
        None,
        q="language_levels__0__gte",
        description="All language path levels must be greater than or equal to this value",
        example="",
    )
    max_language_level: int = Field(
        None,
        q="language_levels__-1__lte",
        description="All language path levels must be less than or equal to this value",
        example="",
    )

    min_skill_level: int = Field(
        None,
        q="skill_levels__0__gte",
        description="All skill path levels must be greater than or equal to this value",
        example=3,
    )
    max_skill_level: int = Field(
        None,
        q="skill_levels__-1__lte",
        description="All skill path levels must be less than or equal to this value",
        example="",
    )

    min_traversal_level: int = Field(
        None,
        q="traversal_levels__0__gte",
        description="All traversal path levels must be greater than or equal to this value",
        example="",
    )
    max_traversal_level: int = Field(
        None,
        q="traversal_levels__-1__lte",
        description="All traversal path levels must be less than or equal to this value",
        example="",
    )

    def filter_keywords(self, values: List[str]) -> Q:
        q = Q()
        for value in values or []:
            q &= (
                Q(label__icontains=value)
                | Q(alternative_labels__icontains=value)
                | Q(description__icontains=value)
            )

        return q

    def filter_ancestors(self, values: List[str]) -> Q:
        q = Q()
        for value in values or []:
            q &= (
                Q(knowledge_ancestors__icontains=value)
                | Q(language_ancestors__icontains=value)
                | Q(skill_ancestors__icontains=value)
                | Q(traversal_ancestors__icontains=value)
            )
        return q


class BackPropagationFilter(FilterSchema):
    ids: List[str] = Field(
        None,
        q="id__in",
        description="A list of skill IDs to back propagate from",
        example=[
            "http://data.europa.eu/esco/skill/ccd0a1d9-afda-43d9-b901-96344886e14d",
            "http://data.europa.eu/esco/skill/19a8293b-8e95-4de3-983f-77484079c389",
        ],
    )


# ---------------------- Occupations ----------------------
class IscoOccupationSchema(ModelSchema):
    class Meta:
        model = IscoOccupation
        fields = "__all__"


class IscoOccupationFilter(FilterSchema):
    ids: List[str] = Field(
        None,
        q="id__in",
        description="A list of IDs that must included in the returned occupations",
        example=[],
    )

    keywords: List[str] = Field(
        None,
        description="Keywords that must be included in occupations's label, alternative labels or description",
        example=["programming"],
    )

    ancestors: List[str] = Field(
        None,
        description="A list of ancestor IDs that must be included in skill's knowledge, language, skill or traversal ancestors",
        example=[],
    )

    children: List[str] = Field(
        None,
        q="children__contains",
        description="A list of children IDs that must be included in skill's children",
        example=[],
    )

    min_level: int = Field(
        None,
        q="levels__0__gte",
        description="All levels must be greater than or equal to this value",
        example="",
    )
    max_level: int = Field(
        None,
        q="levels__-1__lte",
        description="All levels must be less than or equal to this value",
        example="",
    )

    def filter_keywords(self, values: List[str]) -> Q:
        q = Q()
        for value in values or []:
            q &= (
                Q(label__icontains=value)
                | Q(alternative_labels__icontains=value)
                | Q(description__icontains=value)
            )

        return q

    # Regex is used, because contains won't work with json fields as it does with text fields.
    # It looks for for keys/values in the json field instead.
    def filter_ancestors(self, values: List[str]) -> Q:
        return Q(ancestors__regex=r"|".join(values or []))


# ---------------------- Projects ----------------------
class ProjectSchema(ModelSchema):
    class Meta:
        model = Project
        fields = "__all__"

    skills: List[str]
    organizations: List[int]

    @staticmethod
    def resolve_skills(obj):
        return obj.skills.values_list("skill_id", flat=True)

    @staticmethod
    def resolve_organizations(obj):
        return obj.organizations.values_list("organization_id", flat=True)


class ProjectFilter(FilterSchema):
    ids: List[int] = Field(
        None,
        q="id__in",
        description="A list of IDs that must included in the returned projects",
        example=[],
    )

    skill_ids: List[str] = Field(
        None,
        q="skills__skill_id__in",
        description="Only projects that have these skills will be returned",
        example=[
            "http://data.europa.eu/esco/skill/103f7814-d262-4df6-a1b6-759bc51f76cb"
        ],
    )

    keywords: List[str] = Field(
        None,
        description="A keyword that must be included in project's title or objective",
        example=["software"],
    )
    start_date: date = Field(
        None,
        q="start_date__gte",
        description="The start date must be greater than or equal to this value",
        example="2015-01-01",
    )
    end_date: date = Field(
        None,
        q="end_date__lte",
        description="The end date must be less than or equal to this value",
        example="2018-12-31",
    )
    min_total_cost: float = Field(
        None,
        q="total_cost__gte",
        description="The total cost must be greater than or equal to this value",
        example="",
    )
    max_total_cost: float = Field(
        None,
        q="total_cost__lte",
        description="The total cost must be less than or equal to this value",
        example="",
    )
    sources: List[str] = Field(
        None,
        q="source__in",
        description="Only projects from these sources will be returned",
        example=["cordis-fp7"],
    )

    def filter_keywords(self, values: List[str]) -> Q:
        q = Q()
        for value in values or []:
            q &= Q(title__icontains=value) | Q(objective__icontains=value)
        return q


# ---------------------- Organizations ----------------------
class OrganizationSchema(ModelSchema):
    class Meta:
        model = Organization
        fields = "__all__"

    skills: List[str]
    projects: List[int]

    @staticmethod
    def resolve_projects(obj):
        return obj.projects.values_list("project_id", flat=True)

    @staticmethod
    def resolve_skills(obj):
        return obj.skills.values_list("skill_id", flat=True)


class OrganizationFilter(FilterSchema):
    ids: List[int] = Field(
        None,
        q="id__in",
        description="A list of IDs that must included in the returned organizations",
        example=[],
    )

    skill_ids: List[str] = Field(
        None,
        q="skills__skill_id__in",
        description="Only organizations that have these skills will be returned",
        example=None,
    )

    keywords: List[str] = Field(
        None,
        description="Keywords that must be included in organization's name or description",
        example=["software"],
    )

    country: str = Field(
        None,
        q="country__iexact",
        description="Only organizations from this country will be returned",
        example="IT",
    )

    sources: List[str] = Field(
        None,
        q="source__in",
        description="Only organizations from these sources will be returned",
        example=["cordis-fp7"],
    )

    def filter_keywords(self, values: List[str]) -> Q:
        q = Q()
        for value in values or []:
            q &= Q(name__icontains=value) | Q(description__icontains=value)
        return q


# ---------------------- Articles ----------------------
class ArticleSchema(ModelSchema):
    class Meta:
        model = Article
        fields = "__all__"

    skills: List[str]

    @staticmethod
    def resolve_skills(obj):
        return obj.skills.values_list("skill_id", flat=True)


class ArticleFilter(FilterSchema):
    ids: List[int] = Field(
        None,
        q="id__in",
        description="A list of IDs that must included in the returned articles",
        example=[],
    )

    keywords: List[str] = Field(
        None,
        description="Keywords that must be included in article's title, abstract or journal",
        example=["python"],
    )

    skill_ids: List[str] = Field(
        None,
        q="skills__skill_id__in",
        description="Only articles that have these skills will be returned",
        example=[
            "http://data.europa.eu/esco/skill/21d2f96d-35f7-4e3f-9745-c533d2dd6e97"
        ],
    )

    projects: List[int] = Field(
        None,
        q="project_id__in",
        description="Articles that are related to these projects will be returned",
        example=[],
    )

    publication_date_min: date = Field(
        None,
        q="publication_date__gte",
        description="The publication date must be greater than or equal to this value",
        example="",
    )

    publication_date_max: date = Field(
        None,
        q="publication_date__lte",
        description="The publication date must be less than or equal to this value",
        example="",
    )

    sources: List[str] = Field(
        None,
        q="source__in",
        description="Only articles from these sources will be returned",
        example=[],
    )

    def filter_keywords(self, values: List[str]) -> Q:
        q = Q()
        for value in values or []:
            q &= (
                Q(title__icontains=value)
                | Q(summary__icontains=value)
                | Q(journal__icontains=value)
            )
        return q


# ---------------------- Courses ----------------------
class CourseSchema(ModelSchema):
    class Meta:
        model = Course
        fields = "__all__"

    skills: List[str]

    @staticmethod
    def resolve_skills(obj):
        return obj.skills.values_list("skill_id", flat=True)


class CourseFilter(FilterSchema):
    ids: List[int] = Field(
        None,
        q="id__in",
        description="A list of IDs that must included in the returned courses",
        example=[],
    )

    keywords: List[str] = Field(
        None,
        description="Keywords that must be included in course's title, or description",
        example=["python"],
    )

    skill_ids: List[str] = Field(
        None,
        q="skills__skill_id__in",
        description="Only courses that have these skills will be returned",
        example=[
            "http://data.europa.eu/esco/skill/ccd0a1d9-afda-43d9-b901-96344886e14d"
        ],
    )

    min_creation_date: date = Field(
        None,
        q="creation_date__gte",
        description="The creation date must be greater than or equal to this value",
        example="",
    )
    max_creation_date: date = Field(
        None,
        q="creation_date__lte",
        description="The creation date must be less than or equal to this value",
        example="",
    )

    min_rating: float = Field(
        None,
        q="rating__gte",
        description="The rating must be greater than or equal to this value",
        ge=0,
        le=10,
        example="",
    )
    max_rating: float = Field(
        None,
        q="rating__lte",
        description="The rating must be less than or equal to this value",
        ge=0,
        le=10,
        example="",
    )

    min_price: float = Field(
        None,
        q="price__gte",
        description="The price must be greater than or equal to this value",
        ge=0,
        example="",
    )
    max_price: float = Field(
        None,
        q="price__lte",
        description="The price must be less than or equal to this value",
        ge=0,
        example="",
    )

    sources: List[str] = Field(
        None,
        q="source__in",
        description="Only courses from these sources will be returned",
        example=["udemy"],
    )

    def filter_keywords(self, values: List[str]) -> Q:
        q = Q()
        for value in values or []:
            q &= Q(title__icontains=value) | Q(description__icontains=value)
        return q


# ---------------------- Jobs ----------------------
class JobSchema(ModelSchema):
    class Meta:
        model = Job
        fields = "__all__"

    skills: List[str]
    occupations: List[str]

    @staticmethod
    def resolve_skills(obj):
        return obj.skills.values_list("skill_id", flat=True)

    @staticmethod
    def resolve_occupations(obj):
        return obj.occupations.values_list("occupation_id", flat=True)


class JobFilter(FilterSchema):
    ids: List[int] = Field(
        None,
        q="id__in",
        description="A list of IDs that must included in the returned jobs",
        example=[],
    )

    skill_ids: List[str] = Field(
        None,
        q="skills__skill_id__in",
        description="Only jobs that have these skills will be returned",
        example=[
            "http://data.europa.eu/esco/skill/ccd0a1d9-afda-43d9-b901-96344886e14d"
        ],
    )

    occupation_ids: List[str] = Field(
        None,
        q="occupations__occupation_id__in",
        description="Only jobs that have these occupations will be returned",
        example=[],
    )

    organization_ids: List[int] = Field(
        None,
        q="organization_id__in",
        description="Jobs that are related to these organizations will be returned",
        example=[],
    )

    keywords: List[str] = Field(
        None,
        description="Keywords that must be included in job's title, description or location",
        example=["python"],
    )

    min_upload_date: date = Field(
        None,
        q="upload_date__gte",
        description="The upload date must be greater than or equal to this value",
        example="",
    )
    max_upload_date: date = Field(
        None,
        q="upload_date__lte",
        description="The upload date must be less than or equal to this value",
        example="",
    )

    sources: List[str] = Field(
        None,
        q="source__in",
        description="Only jobs from these sources will be returned",
        example=["linkedin"],
    )

    def filter_keywords(self, values: List[str]) -> Q:
        q = Q()
        for value in values or []:
            q &= (
                Q(title__icontains=value)
                | Q(description__icontains=value)
                | Q(location__icontains=value)
                | Q(type__icontains=value)
                | Q(experience_level__icontains=value)
            )
        return q


# ---------------------- Profiles ----------------------
class ProfileSchema(ModelSchema):
    class Meta:
        model = Profile
        fields = "__all__"

    skills: List[str]

    @staticmethod
    def resolve_skills(obj):
        return obj.skills.values_list("skill_id", flat=True)


class ProfileFilter(FilterSchema):
    ids: List[int] = Field(
        None,
        q="id__in",
        description="A list of IDs that must included in the returned profiles",
        example=[],
    )

    skill_ids: List[str] = Field(
        None,
        q="skills__skill_id__in",
        description="Only profiles that have these skills will be returned",
        example=[
            "http://data.europa.eu/esco/skill/ccd0a1d9-afda-43d9-b901-96344886e14d"
        ],
    )

    keywords: List[str] = Field(
        None,
        description="Keywords that must be included in profile's name, content, occupation or location",
        example=["python"],
    )

    sources: List[str] = Field(
        None,
        q="source__in",
        description="Only profiles from these sources will be returned",
        example=["stack-math"],
    )

    def filter_keywords(self, values: List[str]) -> Q:
        q = Q()
        for value in values or []:
            q &= (
                Q(full_name__icontains=value)
                | Q(content__icontains=value)
                | Q(occupation__icontains=value)
                | Q(location__icontains=value)
            )
        return q


# ---------------------- Law Policies ----------------------
class LawPolicySchema(ModelSchema):
    class Meta:
        model = LawPolicy
        fields = "__all__"

    skills: List[str]

    @staticmethod
    def resolve_skills(obj):
        return obj.skills.values_list("skill_id", flat=True)


class LawPolicyFilter(FilterSchema):
    ids: List[int] = Field(
        None,
        q="id__in",
        description="A list of IDs that must included in the returned law policies",
        example=[],
    )

    skill_ids: List[str] = Field(
        None,
        q="skills__skill_id__in",
        description="Only law policies that have these skills will be returned",
        example=[],
    )

    keywords: List[str] = Field(
        None,
        description="Keywords that must be included in law policy's title, summary, or authors",
        example=["software"],
    )

    min_publication_date: date = Field(
        None,
        q="publication_date__gte",
        description="The publication date must be greater than or equal to this value",
        example="",
    )

    max_publication_date: date = Field(
        None,
        q="publication_date__lte",
        description="The publication date must be less than or equal to this value",
        example="",
    )

    min_page_count: int = Field(
        None,
        q="page_count__gte",
        description="The page count must be greater than or equal to this value",
        example="",
    )

    max_page_count: int = Field(
        None,
        q="page_count__lte",
        description="The page count must be less than or equal to this value",
        example="",
    )

    type: str = Field(
        None,
        description="Only law policies with this type will be returned",
        example="",
    )

    sources: List[str] = Field(
        None,
        q="source__in",
        description="Only law policies from these sources will be returned",
        example=["eur_lex"],
    )

    def filter_keywords(self, values: List[str]) -> Q:
        q = Q()
        for value in values or []:
            q &= (
                Q(title__icontains=value)
                | Q(summary__icontains=value)
                | Q(authors__icontains=value)
            )
        return q


# ---------------------- Law Publications ----------------------
class LawPublicationSchema(ModelSchema):
    class Meta:
        model = LawPublication
        fields = "__all__"

    skills: List[str]

    @staticmethod
    def resolve_skills(obj):
        return obj.skills.values_list("skill_id", flat=True)


class LawPublicationFilter(FilterSchema):
    ids: List[int] = Field(
        None,
        q="id__in",
        description="A list of IDs that must included in the returned law publications",
        example=[],
    )

    skill_ids: List[str] = Field(
        None,
        q="skills__skill_id__in",
        description="Only law publications that have these skills will be returned",
        example=[],
    )

    keywords: List[str] = Field(
        None,
        description="Keywords that must be included in law publication's title, authors, summary",
        example=["Greece"],
    )

    isbns: List[str] = Field(
        None,
        q="isbn__in",
        description="Only law publications with these ISBNs will be returned",
        example=[],
    )

    publication_date_min: date = Field(
        None,
        q="publication_date__gte",
        description="The publication date must be greater than or equal to this value",
        example="",
    )

    publication_date_max: date = Field(
        None,
        q="publication_date__lte",
        description="The publication date must be less than or equal to this value",
        example="",
    )

    sources: List[str] = Field(
        None,
        q="source__in",
        description="Only law publications from these sources will be returned",
        example=["ILO"],
    )

    def filter_keywords(self, values: List[str]) -> Q:
        q = Q()
        for value in values or []:
            q &= (
                Q(title__icontains=value)
                | Q(authors__icontains=value)
                | Q(summary__icontains=value)
            )
        return q
