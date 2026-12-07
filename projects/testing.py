"""Helpers for the test suites of all apps."""

from django.contrib.auth import get_user_model

from .models import Project, ProjectMembership


def default_project():
    """A project to file test experiments in (every experiment needs one).

    Every user that exists when it is called becomes an owner, so tests of other
    features (entries, files, trash...) are not blocked by permissions. The
    permission rules themselves are tested in projects/tests.py.
    """
    owner, _ = get_user_model().objects.get_or_create(username="project-owner")
    project, _ = Project.objects.get_or_create(
        identifier="PRJ-TEST", defaults={"title": "Test project", "responsible": owner, "created_by": owner}
    )
    for user in get_user_model().objects.all():
        ProjectMembership.objects.get_or_create(project=project, user=user, defaults={"role": "owner"})
    return project
