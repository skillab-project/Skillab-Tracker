from typing import List

from ninja import Router, Query, Form
from ninja.pagination import paginate

from api.schemas import EscoSkillSchema, EscoSkillFilter
from api.models import EscoSkill


router = Router(tags=["Skill"])


@router.post("", response=List[EscoSkillSchema])
@paginate
def get_skills(request, filters: EscoSkillFilter = Form(...)):
    return filters.filter(EscoSkill.objects.all())

