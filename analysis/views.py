"""Views of the analysis app.

Everything is shown in ONE place: the Analysis tab of the experiment page
(template analysis/_tab.html, data from tab_context()). The views below only
receive the conversion form and serve the image viewer; they never render a
page of their own.
"""

import io
from pathlib import Path
from html import escape

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.core.files.base import ContentFile
from django.db import transaction
from django.urls import reverse
from django.utils import timezone
from django.views import View

from experiments.models import VIEWABLE_IMAGE_SUFFIXES, Attachment, Entry, Experiment
from experiments.richtext import sanitize
from projects.permissions import ExperimentAccessMixin, Role, has_role, visible

from . import tiffview
from .forms import Nd2ToTiffForm, ViewerUploadForm
from . import nuclei
from .models import AnalysisOutput, AnalysisRun, NucleiCount, SubstrateMark
from .services import (FIXED_LABELS, FIXED_SETTINGS, exact_calibration, image_files, near_substrate_plan,
                       nuclei_channel, nuclei_partner, run_count_nuclei, run_nd2_to_tiff, run_remove_near_substrate,
                       run_remove_substrate, substrate_siblings)

TOOLS = ("convert", "viewer", "substrate", "trim", "count")  # "trim" = old link, opens "substrate"  # the cards of the Analysis tab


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
    if tool == "trim":  # step 3 used to be its own card: it is now part ② of the substrate tool
        tool = "substrate"
    stack_files = [f for f in files if f.is_tiff and not (
        f.made_by and f.made_by.workflow != AnalysisRun.Workflow.ND2_TO_TIFF)]  # trimmed files are not marked again
    status = substrate_status(experiment, stack_files)
    marked_ids = set(experiment.substrate_marks.values_list("file_id", flat=True))
    for f in stack_files:
        f.sub_status = status.get(f.pk)
    asked = request.GET.get("file", "")
    order = {"marked": 0, None: 1, "covered": 2, "done": 3}  # open first what still needs work
    first = next((f for f in stack_files if str(f.pk) == asked), None) or (
        min(stack_files, key=lambda f: order[(f.sub_status or (None,))[0]]) if stack_files else None)
    count_files, count_first = count_choices(experiment, files, request.GET.get("file", ""))
    return {
        "tool": tool,
        "count_files": count_files,
        "count_first": count_first,
        "sub_first": first,
        "trimmed_count": sum(1 for f in stack_files if f.sub_status and f.sub_status[0] == "done"
                             and f.pk in marked_ids),
        "nd2_form": Nd2ToTiffForm(experiment=experiment, initial={"inputs": [int(convert)]} if convert.isdigit() else None),
        "fixed_settings": [(FIXED_LABELS[k], v) for k, v in FIXED_SETTINGS.items()],
        "viewer_files": files,
        "other_images": other_images(request.user, experiment),
        "viewer_upload_categories": Attachment.Category.choices,
        "entry_type_choices": Entry.EntryType.choices,
        "stack_files": stack_files,
        "substrate_marks": list(experiment.substrate_marks.select_related("file", "marked_by")
                                .filter(file__is_deleted=False)),
        "view_file": view_file if view_file.isdigit() else "",
        "show_info": request.GET.get("info") == "1",
    }


def count_choices(experiment, files, asked=""):
    """TIFF stacks for the "Count nuclei" tool, and the one to open first.

    First choice: the newest nuclei (Hoechst/DAPI) file of the last step done (step 4, then
    step 3, then the conversion), so the tool opens on the file the protocol asks for.
    """
    counts = {c.file_id: c for c in experiment.nuclei_counts.all()}
    tiffs = [f for f in files if f.is_tiff and not (f.made_by and f.made_by.workflow == AnalysisRun.Workflow.COUNT_NUCLEI)]
    kind_of = dict(AnalysisOutput.objects.filter(file__in=tiffs).values_list("file_id", "kind"))
    rank = {AnalysisOutput.Kind.ABOVE: 0, AnalysisOutput.Kind.SUBSTACK: 1, AnalysisOutput.Kind.CHANNEL: 2}
    for f in tiffs:
        f.count = counts.get(f.pk)
        f.is_nuclei = any(w in f.original_name.lower() for w in nuclei.NUCLEI_WORDS)
    first = next((f for f in tiffs if str(f.pk) == asked), None)
    if not first and tiffs:
        first = min(tiffs, key=lambda f: (f.count is not None, not f.is_nuclei, rank.get(kind_of.get(f.pk), 3)))
    return tiffs, first


def suggested_slices(z):
    """One slice near the start, one in the middle, one near the end (protocol step 5)."""
    if z <= 3:
        return list(range(1, z + 1))
    return sorted({max(1, round(z * 0.25)), max(1, round(z * 0.5)), min(z, round(z * 0.85))})


def count_files_json(experiment, run):
    if not run:
        return []
    return [{"name": o.file.original_name, "kind": o.kind,
             "download": reverse("experiments:attachment_download", args=[experiment.pk, o.file.pk]),
             "view": tab_url(experiment, tool="viewer", view=o.file.pk) if o.file.is_viewable_image else ""}
            for o in run.outputs.select_related("file").filter(file__is_deleted=False)]


def membrane_name(membrane, channel, info, attachment):
    """Name of the membrane channel shown in the pane title (e.g. "WGA 488")."""
    try:
        names = info["channels"] if membrane == attachment else tiffview.describe(membrane.file.path)["channels"]
        return names[channel]
    except (tiffview.ViewError, IndexError, TypeError):
        return "membrane"


def count_state(experiment, attachment):
    """Everything the "Count nuclei" tool needs for one image (JSON)."""
    info = tiffview.describe(attachment.file.path)
    exact_calibration(info, attachment)
    saved = NucleiCount.objects.filter(file=attachment).select_related("counted_by", "membrane", "run").first()
    channel = saved.channel if saved else nuclei_channel(info)
    membrane, membrane_c = nuclei_partner(attachment, info)
    if saved and saved.membrane_id:
        membrane, membrane_c = saved.membrane, saved.membrane_channel or 0
    if membrane == attachment and membrane_c == channel:
        membrane = None
    projection = lambda f: reverse("analysis:count_projection", args=[experiment.pk, f.pk])
    return {
        "file": attachment.pk, "name": attachment.original_name,
        "width": info["width"], "height": info["height"], "z": info["z"], "c": info["c"], "rgb": info["rgb"],
        "channels": info["channels"], "channel": channel, "dtype": info["dtype"],
        "pixel_size_um": info.get("pixel_size_um"), "z_step_um": info.get("z_step_um"),
        "projection": projection(attachment),
        "plane": reverse("analysis:tiff_plane", args=[experiment.pk, attachment.pk]),
        "membrane": None if not membrane else {
            "file": membrane.pk, "name": membrane.original_name, "channel": membrane_c, "projection": projection(membrane),
            "same_file": membrane == attachment,
            "channel_name": membrane_name(membrane, membrane_c, info, attachment),
        },
        "suggested": suggested_slices(info["z"]),
        "saved": None if not saved else {
            "slices": saved.slices, "projection": saved.projection, "points": saved.points, "display": saved.display,
            "counted": saved.counted, "excluded": saved.excluded, "by": str(saved.counted_by),
            "at": timezone.localtime(saved.counted_at).strftime("%Y-%m-%d %H:%M"),
            "files": count_files_json(experiment, saved.run),
        },
    }


def made_from(files):
    """Trimmed files (step 3) already made from these files, newest first."""
    return list(AnalysisOutput.objects.filter(source__in=files, kind=AnalysisOutput.Kind.SUBSTACK,
                                              file__is_deleted=False, run__status=AnalysisRun.Status.SUCCESS)
                .select_related("file", "source", "run").order_by("-run__started_at", "file__original_name"))


def removed_from(output):
    """First removed slice of a trimmed file (from its run record)."""
    return (output.run.input_info.get(str(output.source_id)) or {}).get("removed", [None])[0]


def substrate_status(experiment, stack_files):
    """file id -> short status for the badges of the "Choose" picker:
    ("done", "13/15") | ("marked", "13/15") | ("covered", "13/15") | absent (nothing yet)."""
    status = {}
    for mark in experiment.substrate_marks.select_related("file").filter(file__is_deleted=False):
        files = substrate_siblings(mark)
        done = any(removed_from(o) == mark.substrate_start for o in made_from(files))
        for f in files:
            if f.pk == mark.file_id:
                status[f.pk] = ("done" if done else "marked", mark.ratio)
            else:
                status.setdefault(f.pk, ("done" if done else "covered", mark.ratio))
    return status


def substrate_state(experiment, attachment):
    """Everything the right-hand panel of the substrate tool shows for one image (JSON)."""
    mark = SubstrateMark.objects.filter(file=attachment).select_related("marked_by").first()
    covering = None
    if not mark:  # e.g. the DAPI file of an image whose WGA file is marked
        for other in experiment.substrate_marks.select_related("file", "marked_by").filter(file__is_deleted=False):
            if attachment.pk in {f.pk for f in substrate_siblings(other)}:
                covering = other
                break
    use = mark or covering
    files = substrate_siblings(use) if use else image_files(attachment)
    made = made_from(files)
    current = [o for o in made if use and removed_from(o) == use.substrate_start]
    # ② may have been run several times with the same mark: only the newest run counts
    # (shown in Result and used by ③); the older files stay in the Files tab.
    current = [o for o in current if o.run_id == current[0].run_id] if current else []
    view = lambda o: {"name": o.file.original_name, "url": tab_url(experiment, view=o.file.pk), "size": o.file.size,
                      "download": reverse("experiments:attachment_download", args=[experiment.pk, o.file.pk])}
    return {
        "file": attachment.pk,
        "name": attachment.original_name,
        "others": [f.original_name for f in files if f.pk != attachment.pk],
        "mark": None if not use else {
            "id": use.pk, "start": use.substrate_start, "total": use.total_slices, "ratio": use.ratio,
            "kept": use.kept, "removed": use.removed, "channel": use.channel,
            "on": use.file.original_name, "own": use is mark, "by": str(use.marked_by),
            "at": timezone.localtime(use.marked_at).strftime("%Y-%m-%d %H:%M"),
            "delete": reverse("analysis:substrate_delete", args=[experiment.pk, use.pk]),
        },
        "can_trim": bool(use and use.substrate_start > 1),
        "done": bool(current),
        "made": [view(o) for o in current],
        "download_all": reverse("analysis:substrate_zip", args=[experiment.pk, attachment.pk]) if len(current) > 1 else "",
        "older": bool(made) and not current,  # trimmed with an earlier mark
        "near": near_state(experiment, attachment, use, current, view),
    }


NEAR_DEFAULT_UM = 5.0  # protocol step 4: TNTs are counted at least 5 µm above the glass


def removed_count(output):
    """How many slices a step 4 run removed for this file (0 if none)."""
    removed = (output.run.input_info.get(str(output.source_id)) or {}).get("removed") or []
    return removed[1] - removed[0] + 1 if len(removed) == 2 else 0


def near_state(experiment, attachment, mark, step3, view):
    """Part ③: remove n slices (n x z-step µm of stack) right above the glass, from the step 3 files."""
    if not mark or not step3:
        return {"ready": False}
    z_step = None
    try:
        info = tiffview.describe(step3[0].file.file.path)
        exact_calibration(info, step3[0].file)
        z_step = info.get("z_step_um")
    except Exception:
        pass
    made = list(AnalysisOutput.objects.filter(source__in=[o.file for o in step3], kind=AnalysisOutput.Kind.ABOVE,
                                              file__is_deleted=False, run__status=AnalysisRun.Status.SUCCESS)
                .select_related("file", "source", "run").order_by("-run__started_at", "file__original_name"))
    latest = [o for o in made if o.run_id == made[0].run_id] if made else []
    n_done = removed_count(latest[0]) if latest else None
    plan = None
    if z_step:
        last, n = near_substrate_plan(mark.substrate_start, z_step, NEAR_DEFAULT_UM)
        plan = {"last_kept": last, "removed": n}
    return {
        "ready": True, "z_step_um": z_step, "start": mark.substrate_start, "default_um": NEAR_DEFAULT_UM, "plan": plan,
        "done": bool(latest),
        "n_slices": n_done,
        # thickness really removed, n x z-step (also for runs made before 2026-12-21, which stored a height)
        "thickness_um": n_done * z_step if latest and z_step else None,
        "made": [view(o) for o in latest],
        "download_all": reverse("analysis:substrate_zip", args=[experiment.pk, attachment.pk]) + "?step=4"
        if len(latest) > 1 else "",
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
        back = request.POST.get("next") if request.POST.get("next") in ("substrate", "count") else "viewer"
        form = ViewerUploadForm(request.POST, request.FILES)
        if not form.is_valid():
            for errors in form.errors.values():
                for error in errors:
                    messages.error(request, error)
            return redirect(tab_url(experiment, tool=back))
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
            return redirect(tab_url(experiment, tool=back))
        n = len(saved)
        messages.success(request, f"{n} image{'s' if n > 1 else ''} uploaded. You can also find {'them' if n > 1 else 'it'} in the Files tab.")
        if back in ("substrate", "count"):  # uploaded from the substrate or count tool: open it there
            return redirect(tab_url(experiment, tool=back, file=first_pk))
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
            "side": reverse("analysis:tiff_side", args=[pk, attachment.pk]),
            "value": reverse("analysis:tiff_value", args=[pk, attachment.pk]),
            "origin": _origin(attachment),
        })
        exact_calibration(info, attachment)
        return JsonResponse(info)


def _origin(attachment):
    """Short "where does it come from" for the image details panel (the (i) button has the full record)."""
    output = AnalysisOutput.objects.filter(file=attachment).select_related("run", "source").first()
    if output:
        return {"kind": "conversion" if output.run.workflow == AnalysisRun.Workflow.ND2_TO_TIFF else "substrate",
                "workflow": output.run.get_workflow_display(), "run": output.run.pk,
                "source": output.source.original_name if output.source else "",
                "date": timezone.localtime(output.run.started_at).strftime("%Y-%m-%d") if output.run.started_at else ""}
    return {"kind": "upload", "by": str(attachment.uploaded_by or ""),
            "date": timezone.localtime(attachment.uploaded_at).strftime("%Y-%m-%d") if attachment.uploaded_at else ""}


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


# ---------------------------------------------------------------------------
# "Add to notebook": the current view of the viewer becomes a notebook entry
# ---------------------------------------------------------------------------


def describe_view(info, z, t, channel, project, limits, low_pct, high_pct, bar_um):
    """Plain-language list of what the figure shows (written into the entry)."""
    rows = []
    if info["z"] > 1:
        rows.append(f"maximum intensity projection over {info['z']} slices" if project else f"slice {z + 1} of {info['z']}")
    if info["t"] > 1:
        rows.append(f"time point {t + 1} of {info['t']}")
    if info["rgb"]:
        rows.append("colour image")
    elif info["c"] > 1 and channel == "all":
        rows.append("channels overlaid: " + ", ".join(f"{n} ({c})" for n, c in zip(info["channels"], info["colors"])))
    else:
        rows.append(f"channel: {info['channels'][0 if channel == 'all' else int(channel)]}")
    contrast = f"contrast: black {low_pct:g} %, white {high_pct:g} %"
    if limits and not info["rgb"]:
        contrast += " (values " + "; ".join(f"{lo:.0f}–{hi:.0f}" for lo, hi in limits) + ")"
    rows.append(contrast)
    rows.append(f"scale bar: {bar_um:g} µm" if bar_um else "no scale bar (pixel size unknown)")
    return rows


class SnapshotView(LoginRequiredMixin, ExperimentAccessMixin, View):
    """Save the view shown in the viewer as a figure in a NEW notebook entry.

    The figure is rendered again on the server from the original file (not a
    screenshot of the browser), at up to 2048 px, with the scale bar drawn into
    the picture. It is stored as a normal file of the experiment (checksum,
    Files tab) and the entry lists what the view shows and links to the source.
    The source may belong to another experiment the user can see.
    """

    required_role = Role.EDITOR

    def post(self, request, pk):
        experiment = get_object_or_404(Experiment, pk=pk)
        source = get_object_or_404(Attachment.objects.active().select_related("experiment__project"),
                                   pk=request.POST.get("file", "0") if request.POST.get("file", "").isdigit() else 0,
                                   experiment__is_deleted=False)
        if not source.is_viewable_image or not has_role(request.user, source.experiment.project, Role.VIEWER):
            raise Http404("Image not found.")
        post = request.POST
        def number(name, default=0):
            value = post.get(name, "")
            return int(value) if value.isdigit() else default
        def percent(name, default, low, high):
            try:
                return min(max(float(post.get(name, default)), low), high)
            except ValueError:
                return default
        channel = post.get("c", "all")
        channel = channel if channel == "all" or channel.isdigit() else "all"
        project = post.get("mip") == "1"
        z, t = number("z"), number("t")
        try:
            info = tiffview.describe(source.file.path)
            default_lo, default_hi = info["default_contrast"]
            low_pct, high_pct = percent("lo", default_lo, 0, 50), percent("hi", default_hi, 50, 100)
            z, t = min(z, info["z"] - 1), min(t, info["t"] - 1)
            if channel != "all" and int(channel) >= info["c"]:
                channel = "all"
            image, info, limits, bar_um = tiffview.snapshot(source.file.path, z, t, channel, project, low_pct, high_pct)
        except tiffview.ViewError as exc:
            messages.error(request, f"The figure could not be made: {exc}")
            return redirect(tab_url(experiment, tool="viewer", view=source.pk))

        stem = source.original_name.rsplit(".", 1)[0]
        part = "MIP" if project and info["z"] > 1 else (f"z{z + 1}" if info["z"] > 1 else "")
        chan = "" if info["rgb"] or info["c"] == 1 else ("overlay" if channel == "all" else info["channels"][int(channel)])
        name = "_".join(x for x in (stem, part, chan.replace(" ", "-"), "figure") if x) + ".png"
        buffer = io.BytesIO()
        image.save(buffer, "PNG")
        view_rows = describe_view(info, z, t, channel, project, limits, low_pct, high_pct, bar_um)
        caption = post.get("caption", "").strip()[:2000]
        entry_type = post.get("entry_type", Entry.EntryType.OBSERVATION)
        if entry_type not in Entry.EntryType.values:
            entry_type = Entry.EntryType.OBSERVATION

        with transaction.atomic():
            figure = Attachment(experiment=experiment, category=Attachment.Category.IMAGE, uploaded_by=request.user,
                                description=f"Figure from the image viewer: {source.original_name}, " + "; ".join(view_rows))
            upload = ContentFile(buffer.getvalue(), name=name)
            figure.fill_metadata(upload)
            figure.file.save(name, upload, save=False)
            figure.save()
            img_src = reverse("experiments:attachment_download", args=[experiment.pk, figure.pk]) + "?inline=1"
            source_link = f"{source.experiment.get_absolute_url()}?view={source.pk}&info=1#analysis"
            where = "" if source.experiment_id == experiment.pk else f" (experiment {escape(source.experiment.identifier)})"
            content = (
                "<p><strong>Figure from the image viewer</strong></p>"
                + "".join(f"<p>{escape(line)}</p>" for line in caption.splitlines() if line.strip())
                + f'<p><img src="{img_src}" alt="{escape(name)}" width="100%"></p>'
                + f'<ul><li>Source: <a href="{escape(source_link)}">{escape(source.original_name)}</a>{where}, '
                + f"SHA-256 {source.sha256[:12]}…</li>"
                + "".join(f"<li>{escape(row[0].upper() + row[1:])}</li>" for row in view_rows)
                + f"<li>Rendered at {image.size[0]} × {image.size[1]} px for display (8-bit); "
                + "measure on the original file, not on this figure.</li></ul>"
            )
            entry = Entry.objects.create(experiment=experiment, entry_type=entry_type, content=sanitize(content),
                                         author=request.user)
            figure.entry = entry
            figure.save(update_fields=["entry"])
        messages.success(request, "The view was added to the notebook as a new entry.")
        return redirect(f"{experiment.get_absolute_url()}#entry-{entry.pk}")


# ---------------------------------------------------------------------------
# Step 2 of the TNT workflow: mark where the substrate starts in each z-stack
# ---------------------------------------------------------------------------


class TiffSideView(TiffMixin, View):
    """Side view as PNG. ?axis=xz|yz&pos=&c=&t=&lo=&hi=&size="""

    def get(self, request, pk, file_pk):
        attachment = self.tiff(pk, file_pk)
        axis = request.GET.get("axis", "xz")
        if axis not in ("xz", "yz"):
            axis = "xz"
        try:
            channel = request.GET.get("c", "0")
            channel = channel if channel == "all" else _int(request, "c")
            png, z_scale = tiffview.side_view_png(
                attachment.file.path, axis=axis, pos=_int(request, "pos"), c=channel, t=_int(request, "t"),
                low_pct=_float(request, "lo", 0.1, 0, 50), high_pct=_float(request, "hi", 99.9, 50, 100),
                max_side=_int(request, "size", 1600),
            )
        except tiffview.ViewError as exc:
            return JsonResponse({"error": str(exc)}, status=400)
        response = HttpResponse(png, content_type="image/png")
        response["Cache-Control"] = "private, max-age=3600"
        response["X-Z-Scale"] = f"{z_scale:.4f}"
        return response


class TiffValueView(TiffMixin, View):
    """Raw pixel value(s) under the cursor, as JSON. ?x=&y=&z=&t=&mip=1"""

    def get(self, request, pk, file_pk):
        attachment = self.tiff(pk, file_pk)
        try:
            result = tiffview.pixel_values(attachment.file.path, _int(request, "x"), _int(request, "y"),
                                           z=_int(request, "z"), t=_int(request, "t"),
                                           project=request.GET.get("mip") == "1")
        except (tiffview.ViewError, IndexError, ValueError) as exc:
            return JsonResponse({"error": str(exc)}, status=400)
        return JsonResponse(result)


class TiffZIntensityView(TiffMixin, View):
    """Mean intensity of each slice, as JSON (the chart of the substrate tool). ?c=&t="""

    def get(self, request, pk, file_pk):
        attachment = self.tiff(pk, file_pk)
        try:
            values = tiffview.z_intensity(attachment.file.path, c=_int(request, "c"), t=_int(request, "t"))
        except tiffview.ViewError as exc:
            return JsonResponse({"error": str(exc)}, status=400)
        return JsonResponse({"mean": values})


class SubstrateSaveView(LoginRequiredMixin, ExperimentAccessMixin, View):
    """Save (or change) the substrate slice of one z-stack. Answers JSON."""

    required_role = Role.EDITOR

    def post(self, request, pk):
        experiment = get_object_or_404(Experiment, pk=pk)
        file_id = request.POST.get("file", "")
        attachment = get_object_or_404(Attachment.objects.active(), pk=file_id if file_id.isdigit() else 0,
                                       experiment=experiment)
        if not attachment.is_tiff:
            return JsonResponse({"error": "Only TIFF z-stacks can be marked."}, status=400)
        try:
            info = tiffview.describe(attachment.file.path)
        except tiffview.ViewError as exc:
            return JsonResponse({"error": str(exc)}, status=400)
        start = request.POST.get("start", "")
        if not start.isdigit() or not 1 <= int(start) <= info["z"]:
            return JsonResponse({"error": f"The slice must be between 1 and {info['z']}."}, status=400)
        channel = request.POST.get("c", "0")
        channel_name = info["channels"][int(channel)] if channel.isdigit() and int(channel) < info["c"] else ""
        display = {k: request.POST.get(k, "") for k in ("lo", "hi", "x", "y")}
        mark, created = SubstrateMark.objects.update_or_create(
            file=attachment,
            defaults={"experiment": experiment, "substrate_start": int(start), "total_slices": info["z"],
                      "channel": channel_name, "display": display, "notes": request.POST.get("notes", "")[:500],
                      "marked_by": request.user},
        )
        return JsonResponse({"id": mark.pk, "file": attachment.pk, "name": attachment.original_name,
                             "ratio": mark.ratio, "kept": mark.kept, "removed": mark.removed,
                             "channel": mark.channel, "by": str(request.user),
                             "at": timezone.localtime(mark.marked_at).strftime("%Y-%m-%d %H:%M"),
                             "created": created, "state": substrate_state(experiment, attachment)})


class SubstrateDeleteView(LoginRequiredMixin, ExperimentAccessMixin, View):
    required_role = Role.EDITOR

    def post(self, request, pk, mark_pk):
        mark = get_object_or_404(SubstrateMark, pk=mark_pk, experiment_id=pk)
        file = mark.file
        mark.delete()
        shown = request.POST.get("file", "")
        shown = Attachment.objects.filter(pk=shown, experiment_id=pk).first() if shown.isdigit() else None
        return JsonResponse({"deleted": mark_pk, "file": file.pk, "state": substrate_state(file.experiment, shown or file)})


class SubstrateRemoveView(LoginRequiredMixin, ExperimentAccessMixin, View):
    """Step 3 of the TNT workflow: remove the marked substrate slices into new TIFFs."""

    required_role = Role.EDITOR

    def post(self, request, pk):
        experiment = get_object_or_404(Experiment, pk=pk)
        ids = [int(i) for i in request.POST.getlist("marks") if i.isdigit()]
        marks = list(experiment.substrate_marks.select_related("file").filter(pk__in=ids, file__is_deleted=False))
        if not marks:
            if "application/json" in request.headers.get("Accept", ""):
                return JsonResponse({"ok": False, "message": "Save a mark first."}, status=400)
            messages.error(request, "Save a mark first.")
            return redirect(tab_url(experiment, tool="substrate"))
        run = run_remove_substrate(
            experiment, request.user, marks, include_siblings=request.POST.get("include_siblings") == "on",
            add_entry=request.POST.get("add_entry") == "on", notes=request.POST.get("notes", "")[:500],
        )
        ok = run.status == AnalysisRun.Status.SUCCESS
        n = run.outputs.count()
        text = (f"{n} new TIFF file{'s' if n != 1 else ''} saved (the original files are unchanged)."
                if ok else f"Nothing was saved. {failure_reason(run)}")
        if "application/json" in request.headers.get("Accept", ""):
            shown = request.POST.get("file", "")
            shown = Attachment.objects.filter(pk=shown, experiment=experiment).first() if shown.isdigit() else None
            return JsonResponse({"ok": ok, "message": text, "run": run.pk,
                                 "state": substrate_state(experiment, shown or marks[0].file)}, status=200 if ok else 400)
        (messages.success if ok else messages.error)(request, text)
        return redirect(tab_url(experiment, tool="substrate", file=marks[0].file_id))


class SubstrateStateView(TiffMixin, View):
    """GET: the state of one image in the substrate tool (mark, files covered, new files)."""

    def get(self, request, pk, file_pk):
        attachment = self.tiff(pk, file_pk)
        return JsonResponse(substrate_state(attachment.experiment, attachment))


def made_last(made):
    """Last kept slice, read from a new file name such as ..._z1-16.tif."""
    import re
    found = re.search(r"_z1-(\d+)", made[0]["name"])
    return found.group(1) if found else "N"


class SubstrateZipView(TiffMixin, View):
    """GET: the new TIFFs of one image (made with its current mark) in one .zip file.

    Stored without compression: TIFF pixel data hardly compresses, and the zip is
    then fast to make. The zip is written to a temporary file (not to memory), so
    large stacks are fine; it is deleted once sent.
    """

    def get(self, request, pk, file_pk):
        import tempfile
        import zipfile

        from django.http import FileResponse

        attachment = self.tiff(pk, file_pk)
        state = substrate_state(attachment.experiment, attachment)
        step4 = request.GET.get("step") == "4"
        made = state["near"].get("made", []) if step4 else state["made"]
        if not made:
            raise Http404("No new files for this image yet.")
        ids = [int(item["download"].rstrip("/").rsplit("/", 1)[1]) for item in made]
        files = Attachment.objects.active().filter(pk__in=ids, experiment_id=pk)
        archive = tempfile.TemporaryFile()
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_STORED, allowZip64=True) as zf:
            for f in files:
                zf.write(f.file.path, arcname=f.original_name)
        archive.seek(0)
        keep = state["mark"]["kept"].replace("–", "-")
        if step4:
            near = state["near"]
            keep = f"1-{made_last(made)}" + (f"_minus{near['thickness_um']:g}um" if near.get("thickness_um") else "")
        name = f"{Path(attachment.original_name).stem}_slices_{keep}.zip"
        return FileResponse(archive, as_attachment=True, filename=name, content_type="application/zip")


class SubstrateNearView(LoginRequiredMixin, ExperimentAccessMixin, View):
    """Step 4 of the TNT protocol (part ③ of the substrate tool): from the step 3 files,
    remove n slices (or a thickness in µm, n = thickness / z-step) right above the glass. Answers JSON."""

    required_role = Role.EDITOR

    def post(self, request, pk):
        experiment = get_object_or_404(Experiment, pk=pk)
        file_id = request.POST.get("file", "")
        attachment = get_object_or_404(Attachment.objects.active(), pk=file_id if file_id.isdigit() else 0,
                                       experiment=experiment)
        # The experimentalist chooses a number of slices (sent by the panel) or a thickness in µm (POST "distance").
        slices = request.POST.get("slices", "").strip()
        distance = None
        if slices:
            if not slices.isdigit():
                return JsonResponse({"ok": False, "message": "The number of slices must be a whole number (0 or more)."}, status=400)
            slices = int(slices)
        else:
            slices = None
            try:
                distance = float(request.POST.get("distance", NEAR_DEFAULT_UM))
            except ValueError:
                distance = -1
            if not 0 < distance <= 1000:
                return JsonResponse({"ok": False, "message": "The thickness must be a number of µm above 0."}, status=400)
        state = substrate_state(experiment, attachment)
        if not state["mark"] or not state["done"]:
            return JsonResponse({"ok": False, "message": "Do ② first (remove the substrate slices)."}, status=400)
        mark = SubstrateMark.objects.get(pk=state["mark"]["id"])
        ids = [int(item["download"].rstrip("/").rsplit("/", 1)[1]) for item in state["made"]]
        sources = list(Attachment.objects.active().filter(pk__in=ids).order_by("original_name"))
        run = run_remove_near_substrate(experiment, request.user, mark, sources, distance_um=distance, n_slices=slices,
                                        add_entry=request.POST.get("add_entry") == "on")
        ok = run.status == AnalysisRun.Status.SUCCESS
        n = run.outputs.count()
        text = (f"{n} new TIFF file{'s' if n != 1 else ''} saved (the earlier files are unchanged)."
                if ok else f"Nothing was saved. {failure_reason(run)}")
        return JsonResponse({"ok": ok, "message": text, "run": run.pk, "state": substrate_state(experiment, attachment)},
                            status=200 if ok else 400)


# ---------------------------------------------------------------------------
# Count nuclei (TNT workflow step 5)
# ---------------------------------------------------------------------------


def _slices(request):
    raw = request.GET.get("z", "")
    return [int(v) for v in raw.split(",") if v.strip().isdigit()]


class CountProjectionView(TiffMixin, View):
    """PNG of the Z projection of chosen slices. ?z=3,7,11&m=max|sum|...&c=&lo=&hi=&size=&tint=red"""

    def get(self, request, pk, file_pk):
        attachment = self.tiff(pk, file_pk)
        channel = _int(request, "c")
        method = request.GET.get("m", "max")
        try:
            plane = nuclei.project(attachment.file.path, _slices(request), method, c=channel)
            png, limits = nuclei.render_png(
                plane, low_pct=_float(request, "lo", 0.1, 0, 50), high_pct=_float(request, "hi", 99.9, 50, 100),
                max_side=min(_int(request, "size", 1600) or 1600, tiffview.MAX_SIDE),
                tint=(1.0, 0.35, 0.25) if request.GET.get("tint") == "red" else None,
            )
        except (nuclei.CountError, tiffview.ViewError) as exc:
            return JsonResponse({"error": str(exc)}, status=400)
        response = HttpResponse(png, content_type="image/png")
        response["X-Display-Range"] = f"{limits[0]:g}-{limits[1]:g}"
        response["Cache-Control"] = "private, max-age=86400"
        return response


class CountStateView(TiffMixin, View):
    def get(self, request, pk, file_pk):
        attachment = self.tiff(pk, file_pk)
        try:
            return JsonResponse(count_state(attachment.experiment, attachment))
        except tiffview.ViewError as exc:
            return JsonResponse({"error": str(exc)}, status=400)


class CountSaveView(LoginRequiredMixin, ExperimentAccessMixin, View):
    """Save the count of one image (points, slices, projection) and write its files. Answers JSON."""

    required_role = Role.EDITOR

    def post(self, request, pk):
        experiment = get_object_or_404(Experiment, pk=pk)
        file_id = request.POST.get("file", "")
        attachment = get_object_or_404(Attachment.objects.active(), pk=file_id if file_id.isdigit() else 0,
                                       experiment=experiment)
        if not attachment.is_tiff:
            return JsonResponse({"ok": False, "message": "Nuclei are counted on a TIFF stack."}, status=400)
        membrane_id = request.POST.get("membrane", "")
        membrane = (Attachment.objects.active().filter(pk=membrane_id, experiment=experiment).first()
                    if membrane_id.isdigit() else None)
        membrane_c = request.POST.get("membrane_channel", "")
        method = request.POST.get("projection", "max")
        slices = [int(v) for v in request.POST.get("slices", "").split(",") if v.strip().isdigit()]
        try:
            lo = min(max(float(request.POST.get("lo", 0.1)), 0), 50)
            hi = min(max(float(request.POST.get("hi", 99.9)), 50), 100)
        except ValueError:
            lo, hi = 0.1, 99.9
        channel = request.POST.get("channel", "0")
        try:
            count, run = run_count_nuclei(
                experiment, request.user, attachment, int(channel) if channel.isdigit() else -1, slices, method,
                request.POST.get("points", "[]"), lo, hi, membrane=membrane,
                membrane_channel=int(membrane_c) if membrane_c.isdigit() else None,
                add_entry=request.POST.get("add_entry") == "on",
                save_projection=request.POST.get("save_projection") == "on", notes=request.POST.get("notes", "")[:500],
            )
        except (nuclei.CountError, tiffview.ViewError) as exc:
            return JsonResponse({"ok": False, "message": f"Nothing was saved. {exc}"}, status=400)
        if not count:
            return JsonResponse({"ok": False, "message": f"Nothing was saved. {failure_reason(run)}"}, status=400)
        n = run.outputs.count()
        return JsonResponse({"ok": True, "run": run.pk,
                             "message": f"Count saved: {count.counted} nuclei. {n} files in the Files tab.",
                             "state": count_state(experiment, attachment)})
