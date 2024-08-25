from django.contrib.auth.models import Group, User
from django.contrib import admin
from django_q import models as q_models
from django_q import admin as q_admin


class ReadOnly(admin.ModelAdmin):
    def has_change_permission(self, request, obj=None):
        return False

    def has_add_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


admin.site.unregister(
    [q_models.Failure, q_models.Success, q_models.OrmQ, q_models.Schedule, Group, User]
)

admin.site.site_header = "Skillab Admin"
admin.site.site_title = "Skillab Admin"
admin.site.index_title = "Welcome to Skillab Admin"
admin.site.site_url = "/api/docs"


@admin.register(User)
class ChildClassAdmin(ReadOnly):
    list_display = ["username", "email", "is_staff", "is_active"]
    fields = ["username", "email", "is_staff", "is_active", "date_joined"]


@admin.register(q_models.Failure)
class ChildClassAdmin(q_admin.FailAdmin, ReadOnly):
    list_display = ["func", "started", "short_result"]


@admin.register(q_models.Success)
class ChildClassAdmin(q_admin.TaskAdmin, ReadOnly):
    list_display = ["func", "started", "stopped", "time_taken"]


@admin.register(q_models.Schedule)
class ChildClassAdmin(q_admin.ScheduleAdmin):
    list_display = ["func", "schedule_type", "last_run", "success"]
    list_display_links = ["func"]
    fields = ["name", "func", "schedule_type"]
