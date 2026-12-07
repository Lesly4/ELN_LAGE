"""Context processors add variables to EVERY template (registered in settings.TEMPLATES)."""

from django.db.models import Prefetch

from projects.models import Project

from .models import Experiment


def sidebar(request):
    if not request.user.is_authenticated:
        return {}
    return {
        # Project tree of the sidebar: every project that is not archived, with its
        # experiments (most recently changed first). Two SQL queries in total.
        "sidebar_projects": Project.objects.exclude(status=Project.Status.ARCHIVED)
        .only("pk", "identifier", "title", "status")
        .order_by("identifier")
        .prefetch_related(Prefetch(
            "experiments",  # default manager: trashed experiments are left out
            queryset=Experiment.objects.only("pk", "identifier", "title", "status", "project_id").order_by("-updated_at"),
            to_attr="sidebar_experiments",
        )),
        # Number of experiments in the trash, shown next to the Trash link.
        "trash_count": Experiment.all_objects.in_trash().count(),
    }
