from ninja.pagination import PageNumberPagination, paginate as ninja_paginate


class FastPageNumberPagination(PageNumberPagination):
    def _items_count(self, queryset):
        try:
            return queryset.all().count()
        except AttributeError:
            return len(queryset)

    async def _aitems_count(self, queryset):
        try:
            return await queryset.all().acount()
        except AttributeError:
            return len(queryset)


def paginate(func):
    """
    Decorator to apply pagination to a Ninja API view.
    Uses FastPageNumberPagination for better performance.
    """

    return ninja_paginate(FastPageNumberPagination)(func)
