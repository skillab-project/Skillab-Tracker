from ninja import Router


router = Router(tags=["Basic"])


@router.get("/hello")
def hello(request):
    return "Hello world"
