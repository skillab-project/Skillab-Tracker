from django.conf import settings
from django.contrib import admin
from django.conf.urls.static import static
from django.urls import path
from ninja import NinjaAPI


from api.views.skills import router as basic_router

media_urls = (
    static("/media", document_root=settings.BASE_DIR / "media")
    if settings.DEBUG
    else []
)


api = NinjaAPI(title="Skillab API")
api.add_router("/skills", basic_router)

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/", api.urls),
] + media_urls
