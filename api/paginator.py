from ninja.pagination import PageNumberPagination, paginate as ninja_paginate


def paginate(func):
    return ninja_paginate(PageNumberPagination)(func)
