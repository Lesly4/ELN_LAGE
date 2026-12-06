from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from .models import User


@admin.register(User)
class ResearcherAdmin(UserAdmin):
    # Reuse Django's user admin and add our extra field in its own section.
    fieldsets = UserAdmin.fieldsets + (("Researcher", {"fields": ("orcid",)}),)
