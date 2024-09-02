from ninja import Router
from api.models import Project

router = Router(tags=["Basic"])


@router.get("/hello")
def hello(request):
    return "Hello world"
