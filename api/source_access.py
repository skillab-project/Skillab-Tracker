from django.db.models import QuerySet


PUBLIC_GROUP_NAME = "public"
BLOCKED_JOB_SOURCES = frozenset({"OJA", "eures", "eures-escox"})
BLOCKED_PROFILE_SOURCES = frozenset({"revelio"})


def _get_request_user(request):
    auth_user = getattr(request, "auth", None)
    if auth_user is not None and hasattr(auth_user, "groups"):
        return auth_user

    user = getattr(request, "user", None)
    if user is not None and hasattr(user, "groups"):
        return user

    return None


def is_public_user(request) -> bool:
    user = _get_request_user(request)
    if user is None:
        return False

    return user.groups.filter(name=PUBLIC_GROUP_NAME).exists()


def filter_job_queryset_for_request(request, queryset: QuerySet) -> QuerySet:
    if not is_public_user(request):
        return queryset

    return queryset.exclude(source__in=BLOCKED_JOB_SOURCES)


def filter_job_skill_queryset_for_request(request, queryset: QuerySet) -> QuerySet:
    if not is_public_user(request):
        return queryset

    return queryset.exclude(job__source__in=BLOCKED_JOB_SOURCES)


def filter_profile_queryset_for_request(request, queryset: QuerySet) -> QuerySet:
    if not is_public_user(request):
        return queryset

    return queryset.exclude(source__in=BLOCKED_PROFILE_SOURCES)


def filter_profile_skill_queryset_for_request(request, queryset: QuerySet) -> QuerySet:
    if not is_public_user(request):
        return queryset

    return queryset.exclude(profile__source__in=BLOCKED_PROFILE_SOURCES)
