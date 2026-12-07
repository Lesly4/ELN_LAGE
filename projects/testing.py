"""Helpers for the test suites of all apps."""

from django.contrib.auth import get_user_model

from .models import Project


def default_project():
    """A project to file test experiments in (every experiment needs one)."""
    owner, _ = get_user_model().objects.get_or_create(username="project-owner")
    project, _ = Project.objects.get_or_create(
        identifier="PRJ-TEST", defaults={"title": "Test project", "responsible": owner, "created_by": owner}
    )
    return project
