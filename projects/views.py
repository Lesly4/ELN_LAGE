"""Views of the projects app: list of projects, one project with its experiments,
create / edit / delete."""

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.db.models import Count, Max, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views import View
from django.views.generic import CreateView, DetailView, ListView, UpdateView

from experiments.models import Experiment

from .forms import ProjectForm
from .models import Project


class ProjectListView(LoginRequiredMixin, ListView):
    model = Project
    template_name = "projects/project_list.html"

    def get_queryset(self):
        qs = Project.objects.select_related("responsible").annotate(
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
        context["archived_count"] = Project.objects.filter(status=Project.Status.ARCHIVED).count()
        return context


class ProjectDetailView(LoginRequiredMixin, DetailView):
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
        messages.success(self.request, f"Project {self.object.identifier} created. Add its first experiment.")
        return response


class ProjectUpdateView(LoginRequiredMixin, UpdateView):
    model = Project
    form_class = ProjectForm
    template_name = "projects/project_form.html"

    def get_form(self, form_class=None):
        form = super().get_form(form_class)
        if self.request.GET.get("focus") == "identifier":
            form.fields["identifier"].widget.attrs["autofocus"] = True
        return form


class ProjectDeleteView(LoginRequiredMixin, View):
    """A project can only be deleted when it holds no experiment at all (trash
    included): experiments are never deleted as a side effect."""

    template_name = "projects/project_confirm_delete.html"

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
