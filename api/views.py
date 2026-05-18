from datetime import date
from typing import List, Dict, Set, Literal

from django.contrib.auth import authenticate
from django.db.models import Count
from django.db.models.functions import TruncMonth
import numpy as np
from ninja import Router, Form, Query

from skillab.auth import GlobalAuth
from api.source_access import (
    filter_job_queryset_for_request,
    filter_job_skill_queryset_for_request,
    filter_profile_queryset_for_request,
    filter_profile_skill_queryset_for_request,
)
from api.tasks._helpers import get_descendants
from api.schemas import *
from api.models import *
from api.paginator import paginate


router = Router()


@router.post(
    "/login",
    tags=["Auth"],
    auth=None,
    response={200: str, 403: Literal["Invalid credentials"]},
)
def login(request, data: UserLoginIn):
    user = authenticate(request, username=data.username, password=data.password)

    if user is None:
        return 403, "Invalid credentials"

    return GlobalAuth.generate_token(user)


# ---------------------- Skills ----------------------
@router.post("skills", tags=["Skill"], response=List[EscoSkillSchema])
@paginate
def get_skills(request, filters: EscoSkillFilter = Form(...)):
    return filters.filter(EscoSkill.objects.all())


# ---------------------- Occupations ----------------------
@router.post("occupations", tags=["Occupation"], response=List[IscoOccupationSchema])
@paginate
def get_occupations(request, filters: IscoOccupationFilter = Form(...)):
    return filters.filter(IscoOccupation.objects.all())


# ---------------------- Utility ----------------------
@router.post("utility/skill-back-propagation", tags=["Utility"], response=List[str])
def skill_back_propagation(request, filters: BackPropagationFilter = Form(...)):
    skills = filters.filter(EscoSkill.objects.all())
    backpropagation_set = set()

    for skill in skills:
        backpropagation_set.update(s for p in skill.knowledge_ancestors for s in p)
        backpropagation_set.update(s for p in skill.language_ancestors for s in p)
        backpropagation_set.update(s for p in skill.skill_ancestors for s in p)
        backpropagation_set.update(s for p in skill.traversal_ancestors for s in p)

    return list(backpropagation_set)


@router.post(
    "utility/occupations-back-propagation", tags=["Utility"], response=List[str]
)
def occupation_back_propagation(request, filters: BackPropagationFilter = Form(...)):
    occupations = filters.filter(IscoOccupation.objects.all())
    backpropagation_set = set()

    for occupation in occupations:
        backpropagation_set.update(o for p in occupation.ancestors for o in p)

    return list(backpropagation_set)


@router.post("utility/skills-propagation", tags=["Utility"], response=List[str])
def skills_propagation(request, propagation_in: PropagationIn = Form(...)):
    skills = EscoSkill.objects.all().values("id", "children")
    skill_map: Dict[str, List[str]] = {
        skill["id"]: skill["children"] for skill in skills
    }
    descendant_set: Set[str] = set()

    for skill_id in propagation_in.ids:
        get_descendants(skill_id, skill_map, descendant_set)

    return list(descendant_set)


@router.post("utility/occupations-propagation", tags=["Utility"], response=List[str])
def occupations_propagation(request, propagation_in: PropagationIn = Form(...)):
    occupations = IscoOccupation.objects.all().values("id", "children")
    occupation_map: Dict[str, List[str]] = {
        occupation["id"]: occupation["children"] for occupation in occupations
    }
    descendant_set: Set[str] = set()

    for occupation_id in propagation_in.ids:
        get_descendants(occupation_id, occupation_map, descendant_set)

    return list(descendant_set)


# ---------------------- Projects ----------------------
@router.post("projects", tags=["Project"], response=List[ProjectSchema])
@paginate
def get_projects(request, filters: ProjectFilter = Form(...)):
    return (
        filters.filter(Project.objects.all())
        .prefetch_related("skills", "organizations")
        .distinct()
    )


@router.get("projects/sources", tags=["Project"], response=List[str])
def get_project_sources(request):
    return Project.objects.values_list("source", flat=True).distinct()


# ---------------------- Organizations ----------------------
@router.post("organizations", tags=["Organization"], response=List[OrganizationSchema])
@paginate
def get_organizations(request, filters: OrganizationFilter = Form(...)):
    return (
        filters.filter(Organization.objects.all())
        .prefetch_related("skills", "projects")
        .distinct()
    )


@router.get("organizations/sources", tags=["Organization"], response=List[str])
def get_organization_sources(request):
    return Organization.objects.values_list("source", flat=True).distinct()


# ---------------------- Articles ----------------------
@router.post("articles", tags=["Article"], response=List[ArticleSchema])
@paginate
def get_articles(request, filters: ArticleFilter = Form(...)):
    return filters.filter(Article.objects.all()).prefetch_related("skills").distinct()


@router.get("articles/sources", tags=["Article"], response=List[str])
def get_article_sources(request):
    return Article.objects.values_list("source", flat=True).distinct()


# ---------------------- Courses ----------------------
@router.post("courses", tags=["Course"], response=List[CourseSchema])
@paginate
def get_courses(request, filters: CourseFilter = Form(...)):
    return filters.filter(Course.objects.all()).prefetch_related("skills").distinct()


@router.get("courses/sources", tags=["Course"], response=List[str])
def get_course_sources(request):
    return Course.objects.values_list("source", flat=True).distinct()


# ---------------------- Jobs ----------------------
@router.post("jobs", tags=["Job"], response=List[JobSchema])
@paginate
def get_jobs(request, filters: JobFilter = Form(...)):
    return (
        filters.filter(filter_job_queryset_for_request(request, Job.objects.all()))
        .select_related("organization")
        .prefetch_related("skills", "occupations", "sectors__sector")
        .distinct()
    )


@router.get("jobs/sources", tags=["Job"], response=List[str])
def get_job_sources(request):
    return (
        filter_job_queryset_for_request(request, Job.objects.all())
        .values_list("source", flat=True)
        .distinct()
    )


# ---------------------- Profiles ----------------------
@router.post("profiles", tags=["Profile"], response=List[ProfileSchema])
@paginate
def get_profiles(request, filters: ProfileFilter = Form(...)):
    return (
        filters.filter(filter_profile_queryset_for_request(request, Profile.objects.all()))
        .prefetch_related("skills", "sectors__sector")
        .distinct()
    )


@router.get("profiles/sources", tags=["Profile"], response=List[str])
def get_profile_sources(request):
    return (
        filter_profile_queryset_for_request(request, Profile.objects.all())
        .values_list("source", flat=True)
        .distinct()
    )


# ---------------------- Law Policies ----------------------
@router.post("law-policies", tags=["LawPolicy"], response=List[LawPolicySchema])
@paginate
def get_law_policies(request, filters: LawPolicyFilter = Form(...)):
    return filters.filter(LawPolicy.objects.all()).prefetch_related("skills").distinct()


@router.get("law-policies/sources", tags=["LawPolicy"], response=List[str])
def get_law_policy_sources(request):
    return LawPolicy.objects.values_list("source", flat=True).distinct()


# ---------------------- Law Publications ----------------------
@router.post(
    "law-publications", tags=["LawPublication"], response=List[LawPublicationSchema]
)
@paginate
def get_law_publications(request, filters: LawPublicationFilter = Form(...)):
    return (
        filters.filter(LawPublication.objects.all())
        .prefetch_related("skills")
        .distinct()
    )


@router.get("law-publications/sources", tags=["LawPublication"], response=List[str])
def get_law_publication_sources(request):
    return LawPublication.objects.values_list("source", flat=True).distinct()






# ---------------------- DescriptiveAnalytics ----------------------
@router.get("descriptive-analytics/jobs", tags=["DescriptiveAnalytics"], response=List[dict])
def get_descriptive_analytics_for_jobs(
    request,
    limit: int = 100,
    source: str | None = None,
    occupation_id: str | None = None,
    location_code: str | None = Query(None),
    from_date: date | None = Query(None),
    to_date: date | None = Query(None),
):
    """
    Get descriptive analytics for the skills of the jobs — number of appearances of each skill.
    Optional query params:
        ?limit=100         -> number of skills to include
        ?source=...        -> filter by job source
        ?occupation_id=... -> filter by occupation id
        ?location_code=... -> optional: filter by job location code
        ?from_date=YYYY-MM-DD -> optional: filter by upload_date >= from_date
        ?to_date=YYYY-MM-DD   -> optional: filter by upload_date <= to_date
    """
    qs = filter_job_skill_queryset_for_request(request, JobSkill.objects.all())
    if location_code:
        qs = qs.filter(job__location_code=location_code)
    if source:
        qs = qs.filter(job__source=source)
    if occupation_id:
        qs = qs.filter(job__occupations__occupation_id=occupation_id)
    if from_date:
        qs = qs.filter(job__upload_date__gte=from_date)
    if to_date:
        qs = qs.filter(job__upload_date__lte=to_date)

    rows = (
        qs.values("skill_id", "skill__label")
        .annotate(Freq=Count("id"))
        .order_by("-Freq")[:limit]
    )
    return [
        {
            "Var1": row["skill_id"],
            "label": row["skill__label"],
            "Freq": row["Freq"],
        }
        for row in rows
    ]


@router.get("descriptive-analytics/profiles", tags=["DescriptiveAnalytics"], response=List[dict])
def get_descriptive_analytics_for_profiles(
    request, limit: int = 100, source: str | None = None
):
    """
    Get descriptive analytics for the skills of the profiles — number of appearances of each skill.
    Optional query params:
        ?limit=100  -> number of skills to include
        ?source=... -> filter by profile source
    """
    qs = filter_profile_skill_queryset_for_request(request, ProfileSkill.objects.all())
    if source:
        qs = qs.filter(profile__source=source)

    rows = (
        qs.values("skill_id", "skill__label")
        .annotate(Freq=Count("id"))
        .order_by("-Freq")[:limit]
    )
    return [
        {
            "Var1": row["skill_id"],
            "label": row["skill__label"],
            "Freq": row["Freq"],
        }
        for row in rows
    ]


@router.get("descriptive-analytics/courses", tags=["DescriptiveAnalytics"], response=List[dict])
def get_descriptive_analytics_for_courses(
    request, limit: int = 100, source: str | None = None
):
    """
    Get descriptive analytics for the skills of the courses — number of appearances of each skill.
    Optional query params:
        ?limit=100  -> number of skills to include
        ?source=... -> filter by course source
    """
    qs = CourseSkill.objects.all()
    if source:
        qs = qs.filter(course__source=source)

    rows = (
        qs.values("skill_id", "skill__label")
        .annotate(Freq=Count("id"))
        .order_by("-Freq")[:limit]
    )
    return [
        {
            "Var1": row["skill_id"],
            "label": row["skill__label"],
            "Freq": row["Freq"],
        }
        for row in rows
    ]


@router.get("descriptive-analytics/law-policies", tags=["DescriptiveAnalytics"], response=List[dict])
def get_descriptive_analytics_for_law_policies(
    request, limit: int = 100, source: str | None = None
):
    """
    Get descriptive analytics for the skills of the law policies — number of appearances of each skill.
    Optional query params:
        ?limit=100  -> number of skills to include
        ?source=... -> filter by law policy source
    """
    qs = LawPolicySkill.objects.all()
    if source:
        qs = qs.filter(law_policy__source=source)

    rows = (
        qs.values("skill_id", "skill__label")
        .annotate(Freq=Count("id"))
        .order_by("-Freq")[:limit]
    )
    return [
        {
            "Var1": row["skill_id"],
            "label": row["skill__label"],
            "Freq": row["Freq"],
        }
        for row in rows
    ]




# ---------------------- DescriptiveAnalytics (Locations) ----------------------
@router.get("descriptive-analytics/jobs/locations", tags=["DescriptiveLocations"], response=List[dict])
def get_descriptive_analytics_for_job_locations(
    request, limit: int = 100, source: str | None = None, location_code: str | None = None, occupation_id: str | None = None
):
    """
    Get descriptive analytics for job locations - number of appearances of each location code.
    Optional query params:
        ?limit=100          -> number of location codes to include
        ?source=...         -> filter by job source
        ?location_code=...  -> filter jobs by location_code
        ?occupation_id=...  -> filter by occupation id
    """
    qs = filter_job_queryset_for_request(request, Job.objects.all())
    if source:
        qs = qs.filter(source=source)
    if location_code:
        qs = qs.filter(location_code=location_code)
    if occupation_id:
        qs = qs.filter(occupations__occupation_id=occupation_id)

    rows = (
        qs.exclude(location_code__isnull=True)
        .exclude(location_code="")
        .values("location_code")
        .annotate(Freq=Count("id"))
        .order_by("-Freq")[:limit]
    )
    return [{"Var1": row["location_code"], "Freq": row["Freq"]} for row in rows]


@router.get("descriptive-analytics/profiles/locations", tags=["DescriptiveLocations"], response=List[dict])
def get_descriptive_analytics_for_profile_locations(
    request, limit: int = 100, source: str | None = None
):
    """
    Get descriptive analytics for profile locations - number of appearances of each location.
    Optional query params:
        ?limit=100  -> number of locations to include
        ?source=... -> filter by profile source
    """
    qs = filter_profile_queryset_for_request(request, Profile.objects.all())
    if source:
        qs = qs.filter(source=source)

    rows = (
        qs.exclude(location__isnull=True)
        .exclude(location="")
        .values("location")
        .annotate(Freq=Count("id"))
        .order_by("-Freq")[:limit]
    )
    return [{"Var1": row["location"], "Freq": row["Freq"]} for row in rows]

@router.get("descriptive-analytics/law-policies/types", tags=["DescriptivePolicyTypes"], response=List[dict])
def get_descriptive_analytics_for_law_policy_types(
    request, limit: int = 100, source: str | None = None, type: str | None = None
):
    """
    Get descriptive analytics for law policy types - number of appearances of each type.
    Optional query params:
        ?limit=100  -> number of types to include
        ?source=... -> filter by law policy source
        ?type=...   -> filter by law policy type
    """
    qs = LawPolicy.objects.all()
    if source:
        qs = qs.filter(source=source)
    if type:
        qs = qs.filter(type=type)

    rows = (
        qs.exclude(type__isnull=True)
        .exclude(type="")
        .values("type")
        .annotate(Freq=Count("id"))
        .order_by("-Freq")[:limit]
    )
    return [{"Var1": row["type"], "Freq": row["Freq"]} for row in rows]



    rows = (
        qs.exclude(location__isnull=True)
        .exclude(location="")
        .values("location")
        .annotate(Freq=Count("id"))
        .order_by("-Freq")[:limit]
    )
    return [{"Var1": row["location"], "Freq": row["Freq"]} for row in rows]


# ---------------------- ExploratoryAnalytics (Skills by Location) ----------------------
@router.get("exploratory-analytics/jobs/skills-by-location", tags=["ExploratoryAnalytics"], response=List[dict])
def get_exploratory_analytics_jobs_skills_by_location(
    request,
    limit: int = 100,
    source: str | None = None,
    occupation_id: str | None = None,
    location_code: str | None = Query(None),
    skill_id: str | None = Query(None),
    from_date: date | None = Query(None),
    to_date: date | None = Query(None),
):
    """
    Get exploratory analytics for jobs - skills by location code.
    Optional query params:
        ?limit=100         -> number of (location_code, skill) pairs to include
        ?source=...        -> filter by job source
        ?occupation_id=... -> filter by occupation id
        ?location_code=... -> optional: filter by job location_code
        ?from_date=YYYY-MM-DD -> optional: filter by upload_date >= from_date
        ?to_date=YYYY-MM-DD   -> optional: filter by upload_date <= to_date
    """
    qs = filter_job_skill_queryset_for_request(request, JobSkill.objects.all())
    if location_code:
        qs = qs.filter(job__location_code=location_code)
    if skill_id:
        qs = qs.filter(skill_id=skill_id)
    if source:
        qs = qs.filter(job__source=source)
    if occupation_id:
        qs = qs.filter(job__occupations__occupation_id=occupation_id)
    if from_date:
        qs = qs.filter(job__upload_date__gte=from_date)
    if to_date:
        qs = qs.filter(job__upload_date__lte=to_date)

    rows = list(
        qs.exclude(job__location_code__isnull=True)
        .exclude(job__location_code="")
        .values("job__location_code", "skill_id", "skill__label")
        .annotate(Freq=Count("id"))
        .order_by("-Freq")[:limit]
    )

    return [
        {
            "location_code": row["job__location_code"],
            "Var1": row["skill_id"],
            "label": row["skill__label"],
            "Freq": row["Freq"],
        }
        for row in rows
    ]


@router.get("exploratory-analytics/profiles/skills-by-location", tags=["ExploratoryAnalytics"], response=List[dict])
def get_exploratory_analytics_profiles_skills_by_location(
    request, limit: int = 100, source: str | None = None
):
    """
    Get exploratory analytics for profiles - skills by location.
    Optional query params:
        ?limit=100  -> number of (location, skill) pairs to include
        ?source=... -> filter by profile source
    """
    qs = filter_profile_skill_queryset_for_request(request, ProfileSkill.objects.all())
    if source:
        qs = qs.filter(profile__source=source)

    rows = list(
        qs.exclude(profile__location__isnull=True)
        .exclude(profile__location="")
        .values("profile__location", "skill_id", "skill__label")
        .annotate(Freq=Count("id"))
        .order_by("-Freq")[:limit]
    )

    return [
        {"location": row["profile__location"], "Var1": row["skill_id"], "label": row["skill__label"], "Freq": row["Freq"]}
        for row in rows
    ]


@router.get("exploratory-analytics/law-policies/skills-by-type", tags=["ExploratoryAnalytics"], response=List[dict])
def get_exploratory_analytics_law_policies_skills_by_type(
    request, limit: int = 100, source: str | None = None, type: str | None = None
):
    """
    Get exploratory analytics for law policies - skills by type.
    Optional query params:
        ?limit=100  -> number of (type, skill) pairs to include
        ?source=... -> filter by law policy source
        ?type=...   -> filter by law policy type
    """
    qs = LawPolicySkill.objects.all()
    if source:
        qs = qs.filter(law_policy__source=source)
    if type:
        qs = qs.filter(law_policy__type=type)

    rows = list(
        qs.exclude(law_policy__type__isnull=True)
        .exclude(law_policy__type="")
        .values("law_policy__type", "skill_id", "skill__label")
        .annotate(Freq=Count("id"))
        .order_by("-Freq")[:limit]
    )

    return [
        {"type": row["law_policy__type"], "Var1": row["skill_id"], "label": row["skill__label"], "Freq": row["Freq"]}
        for row in rows
    ]


# ---------------------- TrendAnalytics (Skills per Month) ----------------------
@router.get("trend-analytics/jobs/skills-by-location", tags=["TrendAnalytics"], response=List[dict])
def get_trend_analytics_jobs_skills_by_location(
    request,
    limit: int = 100,
    source: str | None = None,
    occupation_id: str | None = None,
    location_code: str | None = Query(None),
    from_date: date | None = Query(None),
    to_date: date | None = Query(None),
):
    """
    Get trend analytics for jobs - job counts per month by location code.
    Optional query params:
        ?limit=100            -> number of rows to include
        ?source=...           -> filter by job source
        ?occupation_id=...    -> filter by occupation id
        ?location_code=...    -> filter by job location_code
        ?from_date=YYYY-MM-DD -> filter by upload_date >= from_date
        ?to_date=YYYY-MM-DD   -> filter by upload_date <= to_date
    """
    qs = filter_job_queryset_for_request(request, Job.objects.all())
    if location_code:
        qs = qs.filter(location_code=location_code)
    if source:
        qs = qs.filter(source=source)
    if occupation_id:
        qs = qs.filter(occupations__occupation_id=occupation_id)
    if from_date:
        qs = qs.filter(upload_date__gte=from_date)
    if to_date:
        qs = qs.filter(upload_date__lte=to_date)

    rows = list(
        qs.exclude(location_code__isnull=True)
        .exclude(location_code="")
        .exclude(upload_date__isnull=True)
        .annotate(month=TruncMonth("upload_date"))
        .values("location_code", "month")
        .annotate(Freq=Count("id"))
        .order_by("location_code", "month")[:limit]
    )

    return [
        {
            "location_code": row["location_code"],
            "Date": row["month"].strftime("%m/%Y") if row["month"] else None,
            "Freq": row["Freq"],
        }
        for row in rows
    ]
@router.get("trend-analytics/law-policies/skills-by-type", tags=["TrendAnalytics"], response=List[dict])
def get_trend_analytics_law_policies_skills_by_type(
    request,
    limit: int = 100,
    source: str | None = None,
    type: str | None = None,
    from_date: date | None = Query(None),
    to_date: date | None = Query(None),
):
    """
    Get trend analytics for law policies - policy counts per month by type.
    Optional query params:
        ?limit=100            -> number of rows to include
        ?source=...           -> filter by law policy source
        ?type=...             -> filter by law policy type
        ?from_date=YYYY-MM-DD -> filter by publication_date >= from_date
        ?to_date=YYYY-MM-DD   -> filter by publication_date <= to_date
    """
    qs = LawPolicy.objects.all()
    if source:
        qs = qs.filter(source=source)
    if type:
        qs = qs.filter(type=type)
    if from_date:
        qs = qs.filter(publication_date__gte=from_date)
    if to_date:
        qs = qs.filter(publication_date__lte=to_date)

    rows = list(
        qs.exclude(type__isnull=True)
        .exclude(type="")
        .exclude(publication_date__isnull=True)
        .annotate(month=TruncMonth("publication_date"))
        .values("type", "month")
        .annotate(Freq=Count("id"))
        .order_by("type", "month")[:limit]
    )

    return [
        {
            "type": row["type"],
            "Date": row["month"].strftime("%m/%Y") if row["month"] else None,
            "Freq": row["Freq"],
        }
        for row in rows
    ]
# ---------------------- ClusteringAnalytics (Skills Co-occurrence) ----------------------

def _kmeans(points: np.ndarray, k: int, iterations: int = 20) -> List[int]:
    if points.size == 0:
        return []
    n = points.shape[0]
    k = max(1, min(k, n))
    centroids = points[:k].copy()
    labels = np.zeros(n, dtype=int)

    for _ in range(iterations):
        distances = ((points[:, None, :] - centroids[None, :, :]) ** 2).sum(axis=2)
        labels = distances.argmin(axis=1)

        for idx in range(k):
            cluster_points = points[labels == idx]
            if len(cluster_points) > 0:
                centroids[idx] = cluster_points.mean(axis=0)

    return labels.tolist()


def _skills_cooccurrence_clusters(
    request,
    rel_model,
    entity_field: str,
    source: str | None,
    source_filter_field: str | None,
    limit: int,
    k: int,
):
    qs = rel_model.objects.all()
    if rel_model is JobSkill:
        qs = filter_job_skill_queryset_for_request(request, qs)
    elif rel_model is ProfileSkill:
        qs = filter_profile_skill_queryset_for_request(request, qs)

    top_skills = (
        qs.values("skill_id", "skill__label")
        .annotate(Freq=Count("id"))
        .order_by("-Freq")[:limit]
    )

    skill_ids = [row["skill_id"] for row in top_skills]
    labels_by_id = {row["skill_id"]: row["skill__label"] for row in top_skills}

    if not skill_ids:
        return {}

    skill_index = {skill_id: idx for idx, skill_id in enumerate(skill_ids)}
    size = len(skill_ids)
    matrix = np.zeros((size, size), dtype=float)

    qs = qs.filter(skill_id__in=skill_ids)
    if source and source_filter_field:
        qs = qs.filter(**{source_filter_field: source})

    rows = qs.values(entity_field, "skill_id")
    entity_map: Dict[int, List[str]] = {}
    for row in rows:
        entity_id = row[entity_field]
        entity_map.setdefault(entity_id, []).append(row["skill_id"])

    for skill_list in entity_map.values():
        unique_skills = list({s for s in skill_list if s in skill_index})
        for i in range(len(unique_skills)):
            for j in range(i + 1, len(unique_skills)):
                a = skill_index[unique_skills[i]]
                b = skill_index[unique_skills[j]]
                matrix[a, b] += 1
                matrix[b, a] += 1

    X = matrix - matrix.mean(axis=0)
    cov = np.cov(X, rowvar=False)
    eigvals, eigvecs = np.linalg.eigh(cov)
    if eigvecs.shape[1] >= 2:
        idx = np.argsort(eigvals)[-2:]
        components = eigvecs[:, idx]
        coords = X @ components
    elif eigvecs.shape[1] == 1:
        coords = np.column_stack((X @ eigvecs[:, -1], np.zeros(X.shape[0])))
    else:
        coords = np.zeros((X.shape[0], 2))

    cluster_labels = _kmeans(coords, k)
    clusters: Dict[str, List[dict]] = {}
    for i, skill_id in enumerate(skill_ids):
        cluster_name = f"Cluster {cluster_labels[i] + 1}"
        clusters.setdefault(cluster_name, []).append(
            {
                "Var1": skill_id,
                "label": labels_by_id.get(skill_id),
                "X": float(coords[i, 0]) if coords.shape[1] > 0 else 0.0,
                "Y": float(coords[i, 1]) if coords.shape[1] > 1 else 0.0,
            }
        )

    return clusters


@router.get("clustering-analytics/jobs", tags=["ClusteringAnalytics"], response=Dict[str, List[dict]])
def get_clustering_analytics_jobs(
    request, limit: int = 100, k: int = 5, source: str | None = None
):
    """
    Get clustering analytics for job skills based on co-occurrence.
    Optional query params:
        ?limit=100  -> number of top skills to include
        ?k=5        -> number of clusters
        ?source=... -> filter by job source
    """
    return _skills_cooccurrence_clusters(
        request,
        JobSkill,
        "job_id",
        source,
        "job__source",
        limit,
        k,
    )


@router.get("clustering-analytics/profiles", tags=["ClusteringAnalytics"], response=Dict[str, List[dict]])
def get_clustering_analytics_profiles(
    request, limit: int = 100, k: int = 5, source: str | None = None
):
    """
    Get clustering analytics for profile skills based on co-occurrence.
    Optional query params:
        ?limit=100  -> number of top skills to include
        ?k=5        -> number of clusters
        ?source=... -> filter by profile source
    """
    return _skills_cooccurrence_clusters(
        request,
        ProfileSkill,
        "profile_id",
        source,
        "profile__source",
        limit,
        k,
    )


@router.get("clustering-analytics/courses", tags=["ClusteringAnalytics"], response=Dict[str, List[dict]])
def get_clustering_analytics_courses(
    request, limit: int = 100, k: int = 5, source: str | None = None
):
    """
    Get clustering analytics for course skills based on co-occurrence.
    Optional query params:
        ?limit=100  -> number of top skills to include
        ?k=5        -> number of clusters
        ?source=... -> filter by course source
    """
    return _skills_cooccurrence_clusters(
        request,
        CourseSkill,
        "course_id",
        source,
        "course__source",
        limit,
        k,
    )


@router.get("clustering-analytics/law-policies", tags=["ClusteringAnalytics"], response=Dict[str, List[dict]])
def get_clustering_analytics_law_policies(
    request, limit: int = 100, k: int = 5, source: str | None = None
):
    """
    Get clustering analytics for law policy skills based on co-occurrence.
    Optional query params:
        ?limit=100  -> number of top skills to include
        ?k=5        -> number of clusters
        ?source=... -> filter by law policy source
    """
    return _skills_cooccurrence_clusters(
        request,
        LawPolicySkill,
        "law_policy_id",
        source,
        "law_policy__source",
        limit,
        k,
    )
