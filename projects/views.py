"""Views of the projects app: list of projects, one project with its experiments,
create / edit / delete."""

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.mail import send_mail
from django.db.models import Count, Max, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views import View
from django.views.generic import CreateView, DetailView, ListView, UpdateView

from experiments.models import Experiment

from .forms import MemberAddForm, ProjectForm
from .models import Project, ProjectInvitation, ProjectMembership
from .permissions import RANK, ProjectAccessMixin, Role, projects_for


def ensure_owner(project, user, added_by):
    """Make sure user is an owner of the project (creator, responsible person)."""
    membership, created = ProjectMembership.objects.get_or_create(
        project=project, user=user, defaults={"role": Role.OWNER, "added_by": added_by})
    if not created and membership.role != Role.OWNER:
        membership.role = Role.OWNER
        membership.save(update_fields=["role"])


class ProjectListView(LoginRequiredMixin, ListView):
    model = Project
    template_name = "projects/project_list.html"

    def get_queryset(self):
        qs = projects_for(self.request.user).select_related("responsible").annotate(
            # Experiments in the trash are not counted.
            experiment_count=Count("experiments", filter=Q(experiments__is_deleted=False), distinct=True),
            last_activity=Max("experiments__updated_at", filter=Q(experiments__is_deleted=False)),
        )
        q = self.request.GET.get("q", "").strip()
        status = self.request.GET.get("status", "")
        if q:
            qs = qs.filter(Q(title__icontains=q) | Q(identifier__icontains=q) | Q(description__icontains=q))
        if status:
            qs = qs.filter(status=status)
        elif self.request.GET.get("archived") != "1":
            qs = qs.exclude(status=Project.Status.ARCHIVED)
        return qs.order_by("identifier")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["statuses"] = Project.Status.choices
        context["q"] = self.request.GET.get("q", "")
        context["current_status"] = self.request.GET.get("status", "")
        context["show_archived"] = self.request.GET.get("archived") == "1"
        context["archived_count"] = projects_for(self.request.user).filter(status=Project.Status.ARCHIVED).count()
        return context


class ProjectDetailView(LoginRequiredMixin, ProjectAccessMixin, DetailView):
    model = Project
    template_name = "projects/project_detail.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        experiments = (
            self.object.experiments.filter(is_deleted=False)
            .select_related("responsible")
            .annotate(entry_count=Count("entries", filter=Q(entries__is_deleted=False), distinct=True),
                      sample_count=Count("samples", distinct=True))
            .order_by("-start_date", "-created_at")
        )
        by_status = {value: 0 for value, _ in Experiment.Status.choices}
        for experiment in experiments:
            by_status[experiment.status] += 1
        status = self.request.GET.get("status", "")
        q = self.request.GET.get("q", "").strip()
        shown = experiments
        if status:
            shown = shown.filter(status=status)
        if q:
            shown = shown.filter(Q(title__icontains=q) | Q(identifier__icontains=q) | Q(summary__icontains=q))
        context.update(
            experiments=shown,
            experiment_total=len(experiments),
            status_cards=[(value, label, by_status[value]) for value, label in Experiment.Status.choices],
            current_status=status,
            q=q,
            # all_objects: the related manager self.object.experiments hides the trash.
            my_role=self.project_role,
            can_edit=RANK[self.project_role] >= RANK[Role.EDITOR],
            is_owner=self.project_role == Role.OWNER,
            memberships=self.object.memberships.select_related("user").order_by("-role", "user__username"),
            trashed_count=Experiment.all_objects.filter(project=self.object, is_deleted=True).count(),
        )
        return context


class ProjectCreateView(LoginRequiredMixin, CreateView):
    model = Project
    form_class = ProjectForm
    template_name = "projects/project_form.html"

    def get_initial(self):
        return {"responsible": self.request.user}

    def form_valid(self, form):
        form.instance.created_by = self.request.user
        response = super().form_valid(form)
        # The creator and the responsible person become owners of the new project.
        ensure_owner(self.object, self.request.user, self.request.user)
        ensure_owner(self.object, self.object.responsible, self.request.user)
        messages.success(self.request, f"Project {self.object.identifier} created. Add its first experiment.")
        return response


class ProjectUpdateView(LoginRequiredMixin, ProjectAccessMixin, UpdateView):
    model = Project
    form_class = ProjectForm
    template_name = "projects/project_form.html"
    required_role = Role.OWNER

    def form_valid(self, form):
        response = super().form_valid(form)
        if "responsible" in form.changed_data:  # a new responsible person must be able to manage it
            ensure_owner(self.object, self.object.responsible, self.request.user)
        return response

    def get_form(self, form_class=None):
        form = super().get_form(form_class)
        if self.request.GET.get("focus") == "identifier":
            form.fields["identifier"].widget.attrs["autofocus"] = True
        return form


class ProjectDeleteView(LoginRequiredMixin, ProjectAccessMixin, View):
    """A project can only be deleted when it holds no experiment at all (trash
    included): experiments are never deleted as a side effect."""

    template_name = "projects/project_confirm_delete.html"
    required_role = Role.OWNER

    def get(self, request, pk):
        project = get_object_or_404(Project, pk=pk)
        return render(request, self.template_name, self.context(project))

    def post(self, request, pk):
        project = get_object_or_404(Project, pk=pk)
        context = self.context(project)
        if context["experiment_count"]:
            return render(request, self.template_name, context, status=400)
        identifier = project.identifier
        project.delete()
        messages.success(request, f"Project {identifier} deleted.")
        return redirect("projects:list")

    @staticmethod
    def context(project):
        return {
            "project": project,
            # Experiment.all_objects: trashed experiments still belong to the project.
            "experiment_count": Experiment.all_objects.filter(project=project).count(),
        }


class ProjectMembersView(LoginRequiredMixin, ProjectAccessMixin, View):
    """Owners add people, change their role or remove them.

    Rule: a project always keeps at least one owner, otherwise nobody could
    manage it any more (only a Django administrator could).
    """

    template_name = "projects/project_members.html"
    required_role = Role.OWNER

    def get(self, request, pk):
        project = get_object_or_404(Project, pk=pk)
        return self.render(project, MemberAddForm(project=project))

    def post(self, request, pk):
        project = get_object_or_404(Project, pk=pk)
        action = request.POST.get("action")
        if action == "add":
            form = MemberAddForm(request.POST, project=project)
            if not form.is_valid():
                return self.render(project, form, status=400)
            return self.add_by_email(project, form.cleaned_data["email"], form.cleaned_data["role"])
        if action == "cancel_invitation":
            invitation = get_object_or_404(ProjectInvitation, project=project, pk=request.POST.get("invitation"))
            invitation.delete()
            messages.success(request, f"Invitation for {invitation.email} cancelled.")
            return redirect("projects:members", pk=project.pk)

        membership = get_object_or_404(ProjectMembership, project=project, pk=request.POST.get("membership"))
        owners = project.memberships.filter(role=Role.OWNER).count()
        last_owner = membership.role == Role.OWNER and owners == 1
        if action == "role":
            role = request.POST.get("role")
            if role not in RANK:
                messages.error(request, "Unknown role.")
            elif last_owner and role != Role.OWNER:
                messages.error(request, f"{membership.user} is the only owner. Make someone else owner first.")
            else:
                membership.role = role
                membership.save(update_fields=["role"])
                messages.success(request, f"{membership.user} is now {membership.get_role_display().lower()}.")
        elif action == "remove":
            if last_owner:
                messages.error(request, f"{membership.user} is the only owner and cannot be removed.")
            else:
                membership.delete()
                messages.success(request, f"{membership.user} removed from {project.identifier}.")
                if membership.user == request.user and not request.user.is_superuser:
                    return redirect("projects:list")  # you removed yourself: the project is gone from your view
        return redirect("projects:members", pk=project.pk)

    def add_by_email(self, project, email, role):
        """Existing account -> member now. Unknown email -> invitation that waits for sign-up."""
        request = self.request
        role_label = ProjectMembership.Role(role).label.lower()
        accounts = list(get_user_model().objects.filter(email__iexact=email, is_active=True)[:2])
        if len(accounts) > 1:
            messages.error(request, f"Several accounts use {email}. Ask an administrator to fix this first.")
        elif accounts:
            ProjectMembership.objects.create(project=project, user=accounts[0], role=role, added_by=request.user)
            ProjectInvitation.objects.filter(project=project, email=email).delete()
            messages.success(request, f"{accounts[0]} ({email}) added as {role_label}.")
        else:
            ProjectInvitation.objects.update_or_create(project=project, email=email,
                                                       defaults={"role": role, "invited_by": request.user})
            sent = send_invitation_email(request, project, email, role_label)
            messages.info(request, f"Nobody has an account with {email} yet. They are invited as {role_label}: "
                                   "as soon as they sign up with this address, they join the project. "
                                   + ("We emailed them a sign-up link." if sent else
                                      "The invitation email could not be sent; send them the sign-up link yourself."))
        return redirect("projects:members", pk=project.pk)

    def render(self, project, form, status=200):
        return render(self.request, self.template_name, {
            "project": project,
            "form": form,
            "memberships": project.memberships.select_related("user", "added_by").order_by("-role", "user__username"),
            "invitations": project.invitations.select_related("invited_by").order_by("email"),
            "roles": ProjectMembership.Role.choices,
        }, status=status)


def send_invitation_email(request, project, email, role_label):
    """Tell the invited person where to sign up. Returns False if sending failed."""
    signup_url = request.build_absolute_uri(reverse("signup"))
    body = (f"{request.user} invited you to the project \"{project.title}\" ({project.identifier}) "
            f"in the electronic lab notebook, as {role_label}.\n\n"
            f"Create your account with this email address ({email}) here:\n{signup_url}\n\n"
            "You will see the project as soon as your email address is confirmed.")
    try:
        send_mail(f"Invitation to {project.identifier}", body, None, [email])
    except Exception:  # noqa: BLE001 - a mail server problem must not break adding a member
        return False
    return True
