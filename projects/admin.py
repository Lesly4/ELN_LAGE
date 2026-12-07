from django.contrib import admin

from .models import Project, ProjectInvitation, ProjectMembership


class MembershipInline(admin.TabularInline):
    model = ProjectMembership
    extra = 1
    fk_name = "project"
    readonly_fields = ["added_by", "added_at"]


class InvitationInline(admin.TabularInline):
    model = ProjectInvitation
    extra = 0
    readonly_fields = ["invited_by", "invited_at"]


@admin.register(Project)
class ProjectAdmin(admin.ModelAdmin):
    list_display = ["identifier", "title", "status", "responsible", "start_date"]
    list_filter = ["status", "responsible"]
    search_fields = ["identifier", "title", "description"]
    readonly_fields = ["created_by", "created_at", "updated_at"]
    inlines = [MembershipInline, InvitationInline]

    def save_model(self, request, obj, form, change):
        if not change:
            obj.created_by = request.user
        super().save_model(request, obj, form, change)
