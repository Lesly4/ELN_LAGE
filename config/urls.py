"""Top-level URL routing: admin, login/logout, then the experiments app."""

from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("admin/", admin.site.urls),
    # Django's built-in login, logout and password views.
    path("accounts/", include("accounts.urls")),  # sign-up and email confirmation
    path("accounts/", include("django.contrib.auth.urls")),
    path("", include("projects.urls")),  # /projects/...
    path("", include("equipment.urls")),  # /equipment/... and /<pk>/equipment/...
    path("", include("analysis.urls")),  # /<pk>/analysis/...
    path("", include("experiments.urls")),
]
