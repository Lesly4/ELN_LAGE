"""Context processors add variables to EVERY template (registered in settings.TEMPLATES)."""

from django.db.models import Prefetch

from projects.models import Project
from projects.permissions import Role, projects_for, visible

from .models import Experiment


def sidebar(request):
    if not request.user.is_authenticated:
        return {}
    return {
        # Project tree of the sidebar: every project that is not archived, with its
        # experiments (most recently changed first). Two SQL queries in total.
        "sidebar_projects": projects_for(request.user).exclude(status=Project.Status.ARCHIVED)
        .only("pk", "identifier", "title", "status")
        .order_by("identifier")
        .prefetch_related(Prefetch(
            "experiments",  # default manager: trashed experiments are left out
            queryset=Experiment.objects.only("pk", "identifier", "title", "status", "project_id").order_by("-updated_at"),
            to_attr="sidebar_experiments",
        )),
        # Number of experiments in the trash, shown next to the Trash link.
        # (only experiments of projects where the user may restore them)
        "trash_count": visible(Experiment.all_objects.in_trash(), request.user, Role.EDITOR).count(),
    }
