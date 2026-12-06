"""Context processors add variables to EVERY template (registered in settings.TEMPLATES)."""

from .models import Experiment


def sidebar(request):
    if not request.user.is_authenticated:
        return {}
    return {
        # The 5 most recently changed experiments, shown in the left sidebar.
        "sidebar_recent": Experiment.objects.only("pk", "identifier", "title", "status").order_by("-updated_at")[:5],
        # Number of experiments in the trash, shown next to the Trash link.
        "trash_count": Experiment.all_objects.in_trash().count(),
    }
