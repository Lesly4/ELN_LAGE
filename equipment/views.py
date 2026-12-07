"""Views of the equipment app: the lab catalogue, and equipment used in an experiment."""

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.db import transaction
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views import View
from django.views.generic import CreateView, DetailView, ListView, UpdateView

from experiments.models import Experiment
from projects.permissions import ExperimentAccessMixin, Role, visible

from .forms import EquipmentForm, EquipmentUsageForm, SettingFormSet
from .models import Equipment, EquipmentUsage

# ---------------------------------------------------------------------------
# Catalogue
# ---------------------------------------------------------------------------


class EquipmentListView(LoginRequiredMixin, ListView):
    model = Equipment
    paginate_by = 30

    def get_queryset(self):
        qs = Equipment.objects.annotate(
            # Count only experiments that are not in the trash.
            experiment_count=Count("usages__experiment", filter=Q(usages__experiment__is_deleted=False), distinct=True)
        )
        q = self.request.GET.get("q", "").strip()
        category = self.request.GET.get("category", "")
        if q:
            qs = qs.filter(Q(name__icontains=q) | Q(manufacturer__icontains=q) | Q(model__icontains=q)
                           | Q(serial_number__icontains=q) | Q(inventory_number__icontains=q))
        if category:
            qs = qs.filter(category=category)
        if self.request.GET.get("retired") != "1":
            qs = qs.filter(in_service=True)
        return qs.order_by("name")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["categories"] = Equipment.Category.choices
        context["q"] = self.request.GET.get("q", "")
        context["current_category"] = self.request.GET.get("category", "")
        context["show_retired"] = self.request.GET.get("retired") == "1"
        context["retired_count"] = Equipment.objects.filter(in_service=False).count()
        return context


class EquipmentDetailView(LoginRequiredMixin, DetailView):
    model = Equipment

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["usages"] = (
            # Only experiments of projects the user belongs to.
            visible(self.object.usages.filter(experiment__is_deleted=False), self.request.user, path="experiment__project")
            .select_related("experiment").prefetch_related("settings").order_by("-experiment__start_date")
        )
        return context


class EquipmentCreateView(LoginRequiredMixin, CreateView):
    model = Equipment
    form_class = EquipmentForm

    def get_initial(self):
        return {"name": self.request.GET.get("name", "")}

    def form_valid(self, form):
        form.instance.created_by = self.request.user
        messages.success(self.request, f"{form.instance.name} added to the equipment catalogue.")
        return super().form_valid(form)

    def get_success_url(self):
        # Came from an experiment's "add equipment" page? Go back there.
        back = self.request.GET.get("next", "")
        if back.startswith("/") and not back.startswith("//"):
            return back
        return super().get_success_url()


class EquipmentUpdateView(LoginRequiredMixin, UpdateView):
    model = Equipment
    form_class = EquipmentForm

    def form_valid(self, form):
        messages.success(self.request, "Equipment updated.")
        return super().form_valid(form)


class EquipmentDeleteView(LoginRequiredMixin, View):
    """Only equipment never used in any experiment can be deleted."""

    template_name = "equipment/equipment_confirm_delete.html"

    def dispatch(self, request, *args, **kwargs):
        self.equipment = get_object_or_404(Equipment, pk=kwargs["pk"])
        # Experiments in the trash count too: they can still be restored.
        self.usage_count = self.equipment.usages.count()
        return super().dispatch(request, *args, **kwargs)

    def get(self, request, *args, **kwargs):
        return render(request, self.template_name, {"equipment": self.equipment, "usage_count": self.usage_count})

    def post(self, request, *args, **kwargs):
        if self.usage_count:
            messages.error(request, "This equipment is used in experiments and cannot be deleted. Mark it as retired instead.")
            return redirect(self.equipment.get_absolute_url())
        name = self.equipment.name
        self.equipment.delete()
        messages.success(request, f"{name} deleted from the catalogue.")
        return redirect("equipment:list")


# ---------------------------------------------------------------------------
# Equipment used in an experiment (with its settings)
# ---------------------------------------------------------------------------


class UsageFormMixin(LoginRequiredMixin, ExperimentAccessMixin):
    """Shows the usage form and the settings formset together, and saves both."""

    required_role = Role.EDITOR

    template_name = "equipment/usage_form.html"

    def get_experiment(self):
        return get_object_or_404(Experiment, pk=self.kwargs["pk"])  # trashed experiments give 404

    def render_forms(self, form, formset):
        return render(self.request, self.template_name, {
            "experiment": self.experiment, "form": form, "formset": formset, "object": self.object,
        })

    def get(self, request, *args, **kwargs):
        form = EquipmentUsageForm(instance=self.object, experiment=self.experiment)
        formset = SettingFormSet(instance=self.object or EquipmentUsage(), prefix="settings")
        if not self.object:
            formset.extra = 3  # three empty rows to start; "Add a setting" adds more
        return self.render_forms(form, formset)

    def post(self, request, *args, **kwargs):
        form = EquipmentUsageForm(request.POST, instance=self.object, experiment=self.experiment)
        formset = SettingFormSet(request.POST, instance=form.instance, prefix="settings")
        if not (form.is_valid() and formset.is_valid()):
            return self.render_forms(form, formset)
        with transaction.atomic():  # the usage and its settings are saved together
            usage = form.save(commit=False)
            usage.experiment = self.experiment
            if not usage.pk:
                usage.added_by = request.user
            usage.save()
            formset.instance = usage
            # Rows left completely empty are ignored by the formset.
            formset.save()
        messages.success(request, self.success_message.format(usage.equipment))
        return redirect(f"{self.experiment.get_absolute_url()}#equipment")


class UsageCreateView(UsageFormMixin, View):
    success_message = "{} added to the experiment."

    def dispatch(self, request, *args, **kwargs):
        self.experiment = self.get_experiment()
        self.object = None
        return super().dispatch(request, *args, **kwargs)


class UsageUpdateView(UsageFormMixin, View):
    success_message = "Settings of {} updated."

    def dispatch(self, request, *args, **kwargs):
        self.experiment = self.get_experiment()
        self.object = get_object_or_404(EquipmentUsage, experiment=self.experiment, pk=kwargs["child_pk"])
        return super().dispatch(request, *args, **kwargs)


class UsageDeleteView(LoginRequiredMixin, ExperimentAccessMixin, View):
    required_role = Role.EDITOR
    template_name = "experiments/confirm_delete.html"

    def dispatch(self, request, *args, **kwargs):
        self.usage = get_object_or_404(
            EquipmentUsage.objects.select_related("equipment", "experiment"),
            experiment__is_deleted=False, experiment_id=kwargs["pk"], pk=kwargs["child_pk"],
        )
        return super().dispatch(request, *args, **kwargs)

    def get(self, request, *args, **kwargs):
        settings = ", ".join(str(s) for s in self.usage.settings.all())
        return render(request, self.template_name, {
            "experiment": self.usage.experiment,
            "object_label": f"{self.usage.equipment} from this experiment",
            "preview": settings,
            "note": "Its settings for this experiment are deleted. The equipment stays in the catalogue.",
        })

    def post(self, request, *args, **kwargs):
        experiment = self.usage.experiment
        name = str(self.usage.equipment)
        self.usage.delete()
        messages.success(request, f"{name} removed from the experiment.")
        return redirect(f"{experiment.get_absolute_url()}#equipment")
