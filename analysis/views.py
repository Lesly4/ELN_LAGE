"""Views of the analysis app. Every view is scoped to one experiment (pk)."""

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.shortcuts import get_object_or_404, redirect
from django.views.generic import DetailView, FormView

from experiments.models import Attachment, Experiment
from projects.permissions import ExperimentAccessMixin, Role

from .forms import Nd2ToTiffForm
from .models import AnalysisRun
from .services import FIXED_LABELS, FIXED_SETTINGS, run_nd2_to_tiff


class Nd2ToTiffView(LoginRequiredMixin, ExperimentAccessMixin, FormView):
    required_role = Role.EDITOR
    form_class = Nd2ToTiffForm
    template_name = "analysis/nd2_to_tiff_form.html"

    def dispatch(self, request, *args, **kwargs):
        self.experiment = get_object_or_404(Experiment, pk=kwargs["pk"])
        return super().dispatch(request, *args, **kwargs)

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["experiment"] = self.experiment
        return kwargs

    def get_initial(self):
        # ?file=<id> pre-ticks a file (link from the Files tab).
        file_id = self.request.GET.get("file", "")
        return {"inputs": [int(file_id)]} if file_id.isdigit() else {}

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["experiment"] = self.experiment
        context["fixed_settings"] = [(FIXED_LABELS[k], v) for k, v in FIXED_SETTINGS.items()]
        return context

    def form_valid(self, form):
        data = form.cleaned_data
        inputs = list(data["inputs"])
        for uploaded in data["new_files"]:  # new raw files are kept even if conversion fails
            attachment = Attachment(
                experiment=self.experiment, category=Attachment.Category.RAW_DATA,
                description="Microscope file (.nd2) uploaded for conversion", uploaded_by=self.request.user,
            )
            attachment.fill_metadata(uploaded)
            attachment.file.save(uploaded.name, uploaded, save=False)
            attachment.save()
            inputs.append(attachment)
        run = run_nd2_to_tiff(
            self.experiment, self.request.user, inputs, data["multipage"], data["per_channel"],
            prior_steps=data["prior_steps"], notes=data["notes"], add_entry=data["add_entry"],
        )
        if run.status == AnalysisRun.Status.SUCCESS:
            messages.success(self.request, f"Conversion finished: {run.outputs.count()} TIFF files created.")
        else:
            messages.error(self.request, "The conversion failed. The log below says why; no TIFF was kept.")
        return redirect(run.get_absolute_url())


class RunDetailView(LoginRequiredMixin, ExperimentAccessMixin, DetailView):
    template_name = "analysis/run_detail.html"
    context_object_name = "run"
    pk_url_kwarg = "child_pk"

    def get_queryset(self):
        return (AnalysisRun.objects.filter(experiment_id=self.kwargs["pk"], experiment__is_deleted=False)
                .select_related("experiment__project", "started_by", "entry")
                .prefetch_related("inputs", "outputs__file", "outputs__source"))

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        run = self.object
        context["experiment"] = run.experiment
        # Group outputs by source file for the table.
        groups = {}
        for out in run.outputs.all():
            groups.setdefault(out.source, []).append(out)
        context["output_groups"] = groups.items()
        context["input_rows"] = [(a, run.input_info.get(str(a.pk), {})) for a in run.inputs.all()]
        return context
