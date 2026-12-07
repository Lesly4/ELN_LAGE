"""Who may do what, in one place. Every view asks these functions.

Roles are ordered: viewer < editor < owner. A higher role can do everything a
lower one can. Superusers (Django admins) count as owner of every project, so an
administrator can always repair access.
"""

from django.core.exceptions import PermissionDenied
from django.http import Http404

from .models import Project, ProjectMembership

Role = ProjectMembership.Role
RANK = {Role.VIEWER: 1, Role.EDITOR: 2, Role.OWNER: 3}


def roles_at_least(min_role):
    return [role for role, rank in RANK.items() if rank >= RANK[min_role]]


def role_for(user, project):
    """The user's role in the project, or None if they are not a member."""
    if not user.is_authenticated:
        return None
    if user.is_superuser:
        return Role.OWNER
    return ProjectMembership.objects.filter(project=project, user=user).values_list("role", flat=True).first()


def has_role(user, project, min_role):
    role = role_for(user, project)
    return role is not None and RANK[role] >= RANK[min_role]


def projects_for(user, min_role=Role.VIEWER):
    """Projects the user can access with at least this role."""
    if user.is_superuser:
        return Project.objects.all()
    return Project.objects.filter(memberships__user=user, memberships__role__in=roles_at_least(min_role)).distinct()


def visible(queryset, user, min_role=Role.VIEWER, path="project"):
    """Filter any queryset to the rows of projects the user can access.
    path: how to reach the project from the model, e.g. "experiment__project"."""
    if user.is_superuser:
        return queryset
    return queryset.filter(**{
        f"{path}__memberships__user": user,
        f"{path}__memberships__role__in": roles_at_least(min_role),
    }).distinct()


def check(user, project, min_role):
    """Stop the request unless the user has at least min_role in the project.

    Not a member at all -> 404, so outsiders cannot even learn that the
    project or experiment exists. Member with a too-low role -> 403.
    """
    role = role_for(user, project)
    if role is None:
        raise Http404("Not found.")
    if RANK[role] < RANK[min_role]:
        raise PermissionDenied(f"Your role in {project.identifier} ({role}) does not allow this.")
    return role


class ExperimentAccessMixin:
    """For every view whose URL contains the experiment as <pk>.

    Put it right after LoginRequiredMixin. Set required_role on the view.
    Afterwards self.project_role holds the user's role.
    """

    required_role = Role.VIEWER

    def dispatch(self, request, *args, **kwargs):
        from experiments.models import Experiment  # here to avoid a circular import

        if request.user.is_authenticated:
            experiment = Experiment.all_objects.select_related("project").filter(pk=kwargs["pk"]).first()
            if experiment is None:
                raise Http404("No such experiment.")
            self.project_role = check(request.user, experiment.project, self.required_role)
        return super().dispatch(request, *args, **kwargs)


class ProjectAccessMixin:
    """The same for project pages, whose URL contains the project as <pk>."""

    required_role = Role.VIEWER

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated:
            project = Project.objects.filter(pk=kwargs["pk"]).first()
            if project is None:
                raise Http404("No such project.")
            self.project_role = check(request.user, project, self.required_role)
        return super().dispatch(request, *args, **kwargs)
