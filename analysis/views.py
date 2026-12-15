"""Views of the analysis app.

Everything is shown in ONE place: the Analysis tab of the experiment page
(template analysis/_tab.html, data from tab_context()). The views below only
receive the conversion form and serve the image viewer; they never render a
page of their own.
"""

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.db import transaction
from django.urls import reverse
from django.views import View

from experiments.models import VIEWABLE_IMAGE_SUFFIXES, Attachment, Experiment
from projects.permissions import ExperimentAccessMixin, Role, visible

from . import tiffview
from .forms import Nd2ToTiffForm, ViewerUploadForm
from .models import AnalysisRun
from .services import FIXED_LABELS, FIXED_SETTINGS, run_nd2_to_tiff

TOOLS = ("convert", "viewer")  # the cards of the Analysis tab


OTHER_IMAGES_MAX = 500  # images listed from the user's other experiments (newest first)
IMAGE_NAME_REGEX = r"\.(" + "|".join(s.lstrip(".") for s in VIEWABLE_IMAGE_SUFFIXES) + r")$"


def viewer_files(experiment):
    """Images of this experiment that the viewer can show (TIFF, PNG, JPEG, ...)."""
    return list(experiment.attachments.active().filter(original_name__iregex=IMAGE_NAME_REGEX)
                .order_by("-uploaded_at"))


def other_images(user, experiment):
    """Images of the OTHER experiments this user may see, grouped by experiment.
    They are shown in place (nothing is copied); access is checked again when
    an image is opened, through its own experiment's URL."""
    files = (visible(Attachment.objects.active(), user, path="experiment__project")
             .filter(experiment__is_deleted=False, original_name__iregex=IMAGE_NAME_REGEX)
             .exclude(experiment=experiment).select_related("experiment", "uploaded_by")
             .order_by("-uploaded_at")[:OTHER_IMAGES_MAX])
    groups = {}
    for f in files:
        groups.setdefault(f.experiment, []).append(f)
    return sorted(groups.items(), key=lambda item: item[0].identifier)


def failure_reason(run):
    """The reason of a failed run, taken from its log (the log itself is not shown)."""
    return next((line.split("FAILED", 1)[1].lstrip(": ").removeprefix("(unexpected error)").strip()
                 for line in run.log.splitlines() if "FAILED" in line), "")


def tab_context(request, experiment):
    """Everything the Analysis tab needs (called by the experiment page).

    There is no history card: the record of each run (provenance) is shown by
    the (i) button of the viewer, next to the TIFF it produced. Runs stay in the
    database, the admin and the JSON export.
    """
    runs = list(experiment.analysis_runs.select_related("started_by", "entry")
                .prefetch_related("inputs", "outputs__file"))
    made_by = {}
    for run in runs:
        run.input_rows = [(a, run.input_info.get(str(a.pk), {})) for a in run.inputs.all()]
        for output in run.outputs.all():
            made_by[output.file_id] = run
    files = viewer_files(experiment)
    for f in files:
        f.made_by = made_by.get(f.pk)
        if f.made_by:
            f.made_by.siblings = [o for o in f.made_by.outputs.all() if o.file_id != f.pk and not o.file.is_deleted]
    convert = request.GET.get("convert", "")
    view_file = request.GET.get("view", "")
    # Which tool to open directly (otherwise the grid of tools is shown).
    tool = request.GET.get("tool", "")
    if tool not in TOOLS:
        tool = "convert" if convert.isdigit() else "viewer" if view_file.isdigit() else ""
    return {
        "tool": tool,
        "nd2_form": Nd2ToTiffForm(experiment=experiment, initial={"inputs": [int(convert)]} if convert.isdigit() else None),
        "fixed_settings": [(FIXED_LABELS[k], v) for k, v in FIXED_SETTINGS.items()],
        "viewer_files": files,
        "other_images": other_images(request.user, experiment),
        "viewer_upload_categories": Attachment.Category.choices,
        "view_file": view_file if view_file.isdigit() else "",
        "show_info": request.GET.get("info") == "1",
    }


def tab_url(experiment, **params):
    query = "&".join(f"{k}={v}" for k, v in params.items())
    return f"{experiment.get_absolute_url()}{'?' + query if query else ''}#analysis"


class Nd2ToTiffView(LoginRequiredMixin, ExperimentAccessMixin, View):
    """Receives the conversion form of the Analysis tab, then goes back to the tab."""

    required_role = Role.EDITOR

    def get(self, request, pk):
        experiment = get_object_or_404(Experiment, pk=pk)
        file_id = request.GET.get("file", "")
        return redirect(tab_url(experiment, convert=file_id) if file_id.isdigit() else tab_url(experiment, tool="convert"))

    def post(self, request, pk):
        experiment = get_object_or_404(Experiment, pk=pk)
        form = Nd2ToTiffForm(request.POST, request.FILES, experiment=experiment)
        if not form.is_valid():
            for errors in form.errors.values():
                for error in errors:
                    messages.error(request, error)
            return redirect(tab_url(experiment, tool="convert"))
        data = form.cleaned_data
        inputs = list(data["inputs"])
        for uploaded in data["new_files"]:  # new raw files are kept even if conversion fails
            attachment = Attachment(
                experiment=experiment, category=Attachment.Category.RAW_DATA,
                description="Microscope file (.nd2) uploaded for conversion", uploaded_by=request.user,
            )
            attachment.fill_metadata(uploaded)
            attachment.file.save(uploaded.name, uploaded, save=False)
            attachment.save()
            inputs.append(attachment)
        run = run_nd2_to_tiff(
            experiment, request.user, inputs, data["multipage"], data["per_channel"],
            prior_steps=data["prior_steps"], notes=data["notes"], add_entry=data["add_entry"],
        )
        if run.status == AnalysisRun.Status.SUCCESS:
            messages.success(request, f"Conversion finished: {run.outputs.count()} TIFF files created. The first one is shown in the viewer.")
            first = run.outputs.first()
            return redirect(tab_url(experiment, tool="viewer", view=first.file_id if first else ""))
        messages.error(request, f"The conversion failed; no TIFF was kept. Reason: {failure_reason(run) or 'unknown'}")
        return redirect(tab_url(experiment, tool="convert"))


class ViewerUploadView(LoginRequiredMixin, ExperimentAccessMixin, View):
    """Upload images (TIFF, PNG, JPEG ...) from the viewer and show the first one at once.

    Each file is opened with the viewer's own reader before it is kept: a file
    that cannot be read as an image is refused and removed, so the viewer list only
    holds images it can show. All-or-nothing, like the conversion.
    """

    required_role = Role.EDITOR

    def get(self, request, pk):
        return redirect(tab_url(get_object_or_404(Experiment, pk=pk), tool="viewer"))

    def post(self, request, pk):
        experiment = get_object_or_404(Experiment, pk=pk)
        form = ViewerUploadForm(request.POST, request.FILES)
        if not form.is_valid():
            for errors in form.errors.values():
                for error in errors:
                    messages.error(request, error)
            return redirect(tab_url(experiment, tool="viewer"))
        saved, first_pk = [], None
        try:
            with transaction.atomic():
                for uploaded in form.cleaned_data["files"]:
                    attachment = Attachment(
                        experiment=experiment, category=form.cleaned_data["category"],
                        description=form.cleaned_data["description"] or "Uploaded from the image viewer",
                        uploaded_by=request.user,
                    )
                    attachment.fill_metadata(uploaded)
                    attachment.file.save(uploaded.name, uploaded, save=False)
                    saved.append(attachment.file.name)
                    attachment.save()
                    first_pk = first_pk or attachment.pk
                    try:
                        tiffview.describe(attachment.file.path)
                    except tiffview.ViewError as exc:
                        raise tiffview.ViewError(f"{uploaded.name}: {exc}") from exc
        except tiffview.ViewError as exc:
            storage = Attachment._meta.get_field("file").storage
            for name in saved:  # the database rows were rolled back; remove the files too
                storage.delete(name)
            messages.error(request, f"Nothing was uploaded. {exc}")
            return redirect(tab_url(experiment, tool="viewer"))
        n = len(saved)
        messages.success(request, f"{n} image{'s' if n > 1 else ''} uploaded. You can also find {'them' if n > 1 else 'it'} in the Files tab.")
        return redirect(tab_url(experiment, tool="viewer", view=first_pk))


class RunDetailView(LoginRequiredMixin, ExperimentAccessMixin, View):
    """Old address of a run page: now opens the viewer on its first TIFF, with the (i) panel open."""

    def get(self, request, pk, child_pk):
        run = get_object_or_404(AnalysisRun, pk=child_pk, experiment_id=pk, experiment__is_deleted=False)
        return redirect(run.get_absolute_url())


# ---------------------------------------------------------------------------
# Image viewer (TIFF, PNG, JPEG ... of the experiment, shown in the page)
# ---------------------------------------------------------------------------


class TiffMixin(LoginRequiredMixin, ExperimentAccessMixin):
    required_role = Role.VIEWER

    def tiff(self, pk, file_pk):
        attachment = get_object_or_404(Attachment.objects.active(), pk=file_pk, experiment_id=pk,
                                       experiment__is_deleted=False)
        if not attachment.is_viewable_image:
            raise Http404("This file type cannot be shown in the viewer.")
        return attachment


def _int(request, name, default=0):
    value = request.GET.get(name, "")
    return int(value) if value.lstrip("-").isdigit() else default


def _float(request, name, default, low, high):
    if name not in request.GET:
        return default
    try:
        return min(max(float(request.GET[name]), low), high)
    except ValueError:
        return default


class TiffInfoView(TiffMixin, View):
    def get(self, request, pk, file_pk):
        attachment = self.tiff(pk, file_pk)
        try:
            info = tiffview.describe(attachment.file.path)
        except tiffview.ViewError as exc:
            return JsonResponse({"error": str(exc)}, status=400)
        info.update({
            "name": attachment.original_name,
            "size": attachment.size,
            "download": reverse("experiments:attachment_download", args=[pk, attachment.pk]),
            "plane": reverse("analysis:tiff_plane", args=[pk, attachment.pk]),
        })
        return JsonResponse(info)


class TiffPlaneView(TiffMixin, View):
    """One plane as PNG. ?z=&t=&c=all|<n>&mip=1&lo=&hi=&size="""

    def get(self, request, pk, file_pk):
        attachment = self.tiff(pk, file_pk)
        channel = request.GET.get("c", "all")
        if channel != "all" and not channel.isdigit():
            channel = "all"
        try:
            png, limits = tiffview.render_png(
                attachment.file.path, z=_int(request, "z"), t=_int(request, "t"), channel=channel,
                project=request.GET.get("mip") == "1",
                low_pct=_float(request, "lo", None, 0, 50), high_pct=_float(request, "hi", None, 50, 100),
                max_side=_int(request, "size", 1600),
            )
        except tiffview.ViewError as exc:
            return JsonResponse({"error": str(exc)}, status=400)
        response = HttpResponse(png, content_type="image/png")
        response["X-Display-Range"] = ";".join(f"{lo:g}-{hi:g}" for lo, hi in limits)
        # The file never changes (checksum), so the same view can be cached by the browser.
        response["Cache-Control"] = "private, max-age=86400"
        return response
