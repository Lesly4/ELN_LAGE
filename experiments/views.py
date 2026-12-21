"""Views of the experiments app.

We use Django's generic class-based views (CBVs): ListView, DetailView,
CreateView, UpdateView. They implement the usual "show a list / show one
object / display and process a form" logic; we only customise what differs.
LoginRequiredMixin redirects anonymous visitors to the login page.
"""

from django.contrib.auth.mixins import LoginRequiredMixin
from django.db.models import Count, Prefetch, Q
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.contrib import messages
from django.db import transaction
from django.conf import settings
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views import View
from PIL import Image as PILImage
from django.views.generic import CreateView, DetailView, FormView, ListView, UpdateView

from projects.permissions import ExperimentAccessMixin, Role, projects_for, visible

from .export import experiment_to_dict, experiment_to_pdf
from . import uploads
from .forms import AttachmentEditForm, AttachmentUploadForm, DeleteForm, EntryEditForm, EntryForm, ExperimentForm, SampleForm
from .models import Attachment, AttachmentRevision, Entry, EntryRevision, Experiment, Sample
from .richtext import to_text


class ExperimentListView(LoginRequiredMixin, ListView):
    model = Experiment
    paginate_by = 20

    def get_queryset(self):
        qs = (
            visible(super().get_queryset(), self.request.user)  # only projects the user belongs to
            .select_related("responsible", "project")
            .order_by("-start_date", "-created_at")
            # Count related rows in the same SQL query (shown in the table).
            .annotate(
                entry_count=Count("entries", distinct=True),
                sample_count=Count("samples", distinct=True),
            )
        )
        query = self.request.GET.get("q", "").strip()
        status = self.request.GET.get("status", "")
        if query:
            qs = qs.filter(
                Q(title__icontains=query)
                | Q(identifier__icontains=query)
                | Q(summary__icontains=query)
            )
        if status:
            qs = qs.filter(status=status)
        if self.request.GET.get("project", "").isdigit():
            qs = qs.filter(project_id=self.request.GET["project"])
        return qs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["statuses"] = Experiment.Status.choices
        # Number of experiments per status, for the summary cards at the top.
        by_status = dict(visible(Experiment.objects, self.request.user).order_by()
                         .values_list("status").annotate(n=Count("id", distinct=True)))
        context["status_cards"] = [
            (value, label, by_status.get(value, 0)) for value, label in Experiment.Status.choices
        ]
        context["total_count"] = sum(by_status.values())
        context["q"] = self.request.GET.get("q", "")
        context["current_status"] = self.request.GET.get("status", "")
        return context


class ExperimentDetailView(LoginRequiredMixin, ExperimentAccessMixin, DetailView):
    model = Experiment

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        experiment = self.object
        context["can_edit"] = self.project_role in (Role.EDITOR, Role.OWNER)
        context["entries"] = (
            experiment.entries.active()
            .select_related("author", "amends")
            .prefetch_related(
                "samples", "amendments", "revisions__edited_by",
                Prefetch("attachments", queryset=Attachment.objects.active()),
            )
        )
        context["samples"] = experiment.samples.annotate(
            entry_count=Count("entries", filter=Q(entries__is_deleted=False))
        )
        # (value, label, count) for each entry type present, for the filter chips.
        rows = experiment.entries.active().order_by().values("entry_type").annotate(n=Count("id"))
        counts = {row["entry_type"]: row["n"] for row in rows}
        context["type_counts"] = [
            (value, label, counts[value]) for value, label in Entry.EntryType.choices if value in counts
        ]
        # Empty forms shown at the bottom of the page for quick logging.
        context["entry_form"] = EntryForm(experiment=experiment)
        context["sample_form"] = SampleForm(experiment=experiment)
        attachments = experiment.attachments.active().select_related("uploaded_by", "entry").prefetch_related("revisions__edited_by")
        context["attachments"] = attachments
        context["images"] = [a for a in attachments if a.is_previewable_image]
        context["upload_form"] = AttachmentUploadForm(experiment=experiment)
        context["equipment_used"] = experiment.equipment_used.select_related("equipment", "entry").prefetch_related("settings")
        from analysis.views import tab_context  # the Analysis tab gets its data from its own app
        context.update(tab_context(self.request, experiment))
        return context


class ExperimentCreateView(LoginRequiredMixin, CreateView):
    model = Experiment
    form_class = ExperimentForm

    def get_initial(self):
        # Sensible defaults: the person creating it is responsible for it, and
        # "New experiment" on a project page (?project=<pk>) pre-selects that project.
        initial = {"responsible": self.request.user}
        project = self.chosen_project()
        if project:
            initial["project"] = project
        return initial

    def chosen_project(self):
        pk = self.request.GET.get("project", "")
        return projects_for(self.request.user, Role.EDITOR).filter(pk=pk).first() if pk.isdigit() else None

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["user"] = self.request.user  # the form offers only projects the user can write to
        return kwargs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["project"] = self.chosen_project()
        return context

    def form_valid(self, form):
        form.instance.created_by = self.request.user
        return super().form_valid(form)


class ExperimentUpdateView(LoginRequiredMixin, ExperimentAccessMixin, UpdateView):
    model = Experiment
    form_class = ExperimentForm
    required_role = Role.EDITOR

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["user"] = self.request.user  # it can only be moved to projects the user can write to
        return kwargs

    def get_form(self, form_class=None):
        form = super().get_form(form_class)
        # The pencil next to the ID on the experiment page opens this form with ?focus=identifier.
        if self.request.GET.get("focus") == "identifier":
            form.fields["identifier"].widget.attrs["autofocus"] = True
        return form


class ExperimentChildCreateView(LoginRequiredMixin, ExperimentAccessMixin, CreateView):
    """Shared logic for objects created inside an experiment (entry, sample)."""

    required_role = Role.EDITOR

    def dispatch(self, request, *args, **kwargs):
        self.experiment = get_object_or_404(Experiment, pk=kwargs["pk"])
        return super().dispatch(request, *args, **kwargs)

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["experiment"] = self.experiment
        return kwargs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["experiment"] = self.experiment
        return context

    def get_success_url(self):
        return self.experiment.get_absolute_url()


class EntryCreateView(ExperimentChildCreateView):
    form_class = EntryForm
    template_name = "experiments/entry_form.html"

    def form_valid(self, form):
        form.instance.experiment = self.experiment
        form.instance.author = self.request.user
        return super().form_valid(form)

    def get_success_url(self):
        return f"{self.experiment.get_absolute_url()}#entry-{self.object.pk}"


class SampleCreateView(ExperimentChildCreateView):
    form_class = SampleForm
    template_name = "experiments/sample_form.html"

    def get_success_url(self):
        return f"{self.experiment.get_absolute_url()}#samples"  # reopen the Samples tab

    def form_valid(self, form):
        form.instance.experiment = self.experiment
        return super().form_valid(form)


class ExperimentExportView(LoginRequiredMixin, ExperimentAccessMixin, View):
    """Download one experiment as JSON or PDF: /<pk>/export/json/ or /pdf/."""

    def get(self, request, pk, fmt):
        if fmt not in ("json", "pdf"):
            raise Http404("Unknown export format")
        experiment = get_object_or_404(Experiment, pk=pk)
        filename = experiment.safe_identifier  # custom IDs may contain characters not allowed in file names
        if fmt == "json":
            data = experiment_to_dict(experiment, exported_by=request.user)
            response = JsonResponse(data, json_dumps_params={"indent": 2, "ensure_ascii": False})
            filename += ".json"
        else:
            response = HttpResponse(experiment_to_pdf(experiment, exported_by=request.user),
                                    content_type="application/pdf")
            filename += ".pdf"
        # "attachment" makes the browser download the file instead of showing it.
        response["Content-Disposition"] = f'attachment; filename="{filename}"'
        return response


# ---------------------------------------------------------------------------
# Editing and deleting entries and samples
# ---------------------------------------------------------------------------


class ExperimentChildMixin(LoginRequiredMixin, ExperimentAccessMixin):
    """For objects that belong to an experiment: /<pk>/<thing>/<child_pk>/..."""

    required_role = Role.EDITOR

    def get_queryset(self):
        # Restricting to this experiment means a wrong URL gives 404, not someone else's data.
        return self.model.objects.filter(experiment_id=self.kwargs["pk"], experiment__is_deleted=False)

    def get_object(self, queryset=None):
        return get_object_or_404(self.get_queryset(), pk=self.kwargs["child_pk"])

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["experiment"] = self.object.experiment
        return kwargs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["experiment"] = self.object.experiment
        return context


class EntryUpdateView(ExperimentChildMixin, UpdateView):
    model = Entry
    form_class = EntryEditForm
    template_name = "experiments/entry_form.html"

    def get_queryset(self):
        return super().get_queryset().active()

    @transaction.atomic  # the revision and the edit are saved together, or not at all
    def form_valid(self, form):
        if not form.has_changed() or form.changed_data == ["reason"]:
            messages.info(self.request, "No changes to save.")
            return redirect(self.get_success_url())
        old = Entry.objects.get(pk=self.object.pk)  # values still in the database
        EntryRevision.snapshot(old, edited_by=self.request.user, reason=form.cleaned_data["reason"])
        form.instance.last_edited_at = timezone.now()
        messages.success(self.request, "Entry updated. The previous version is kept in its history.")
        return super().form_valid(form)

    def get_success_url(self):
        return f"{self.object.experiment.get_absolute_url()}#entry-{self.object.pk}"


class EntryDeleteView(LoginRequiredMixin, ExperimentAccessMixin, View):
    required_role = Role.EDITOR
    """Soft delete: the entry is hidden but stays in the database."""

    template_name = "experiments/confirm_delete.html"

    def dispatch(self, request, *args, **kwargs):
        self.entry = get_object_or_404(Entry.objects.active(), experiment__is_deleted=False, experiment_id=kwargs["pk"], pk=kwargs["child_pk"])
        return super().dispatch(request, *args, **kwargs)

    def get(self, request, *args, **kwargs):
        return render(request, self.template_name, self._context(DeleteForm()))

    def post(self, request, *args, **kwargs):
        form = DeleteForm(request.POST)
        if not form.is_valid():
            return render(request, self.template_name, self._context(form))
        entry = self.entry
        entry.is_deleted = True
        entry.deleted_at = timezone.now()
        entry.deleted_by = request.user
        entry.deletion_reason = form.cleaned_data["reason"]
        entry.save(update_fields=["is_deleted", "deleted_at", "deleted_by", "deletion_reason"])
        messages.success(request, "Entry deleted. An administrator can still see it in the admin.")
        return redirect(entry.experiment.get_absolute_url())

    def _context(self, form):
        return {
            "form": form,
            "experiment": self.entry.experiment,
            "object_label": f"{self.entry.get_entry_type_display()} of {timezone.localtime(self.entry.occurred_at):%Y-%m-%d %H:%M}",
            "preview": to_text(self.entry.content),
            "note": "The entry will disappear from the notebook and exports, but it is kept in the database "
                    "with who deleted it, when and why.",
        }


class SampleUpdateView(ExperimentChildMixin, UpdateView):
    model = Sample
    form_class = SampleForm
    template_name = "experiments/sample_form.html"

    def get_success_url(self):
        messages.success(self.request, "Sample updated.")
        return f"{self.object.experiment.get_absolute_url()}#samples"


class SampleDeleteView(LoginRequiredMixin, ExperimentAccessMixin, View):
    required_role = Role.EDITOR
    """Samples are deleted for real; entries that mentioned them are kept."""

    template_name = "experiments/confirm_delete.html"

    def dispatch(self, request, *args, **kwargs):
        self.sample = get_object_or_404(Sample, experiment__is_deleted=False, experiment_id=kwargs["pk"], pk=kwargs["child_pk"])
        return super().dispatch(request, *args, **kwargs)

    def get(self, request, *args, **kwargs):
        n = self.sample.entries.active().count()
        note = "This cannot be undone."
        if n:
            note = f"{n} entr{'y mentions' if n == 1 else 'ies mention'} this sample. The entries are kept, but the link to the sample is removed. " + note
        return render(request, self.template_name, {
            "experiment": self.sample.experiment,
            "object_label": f"sample {self.sample.label}",
            "preview": self.sample.condition,
            "note": note,
        })

    def post(self, request, *args, **kwargs):
        experiment = self.sample.experiment
        label = self.sample.label
        self.sample.delete()
        messages.success(request, f"Sample {label} deleted.")
        return redirect(f"{experiment.get_absolute_url()}#samples")


# ---------------------------------------------------------------------------
# Files (attachments)
# ---------------------------------------------------------------------------


class AttachmentUploadView(LoginRequiredMixin, ExperimentAccessMixin, FormView):
    required_role = Role.EDITOR
    form_class = AttachmentUploadForm
    template_name = "experiments/attachment_form.html"

    def dispatch(self, request, *args, **kwargs):
        self.experiment = get_object_or_404(Experiment, pk=kwargs["pk"])
        return super().dispatch(request, *args, **kwargs)

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["experiment"] = self.experiment
        return kwargs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["experiment"] = self.experiment
        return context

    @transaction.atomic
    def form_valid(self, form):
        for uploaded in form.cleaned_data["files"]:
            attachment = Attachment(
                experiment=self.experiment,
                entry=form.cleaned_data["entry"],
                category=form.cleaned_data["category"],
                description=form.cleaned_data["description"],
                uploaded_by=self.request.user,
            )
            attachment.fill_metadata(uploaded)
            attachment.file.save(uploaded.name, uploaded, save=False)  # writes to disk
            attachment.save()
        n = len(form.cleaned_data["files"])
        messages.success(self.request, f"{n} file{'s' if n > 1 else ''} uploaded.")
        return redirect(f"{self.experiment.get_absolute_url()}#files")


class EntryImageUploadView(LoginRequiredMixin, ExperimentAccessMixin, View):
    required_role = Role.EDITOR
    """Called by the editor's image button (JavaScript). Saves the image as a file
    of the experiment (so it has a checksum and appears in the Files tab) and
    returns the address to show it inside the entry."""

    def post(self, request, pk):
        experiment = get_object_or_404(Experiment, pk=pk)
        uploaded = request.FILES.get("image")
        if uploaded is None:
            return JsonResponse({"error": "No image received."}, status=400)
        if uploads.too_big([uploaded]):
            return JsonResponse({"error": f"The image is larger than {uploads.limit_label()}."}, status=400)
        attachment = Attachment(
            experiment=experiment, category=Attachment.Category.IMAGE,
            description="Image inserted in a notebook entry", uploaded_by=request.user,
        )
        attachment.fill_metadata(uploaded)
        if not attachment.is_previewable_image:
            return JsonResponse({"error": "Only PNG, JPEG, GIF and WebP images can be shown in an entry."}, status=400)
        try:  # check that the content really is an image, not only the file name
            with PILImage.open(uploaded) as img:
                img.verify()
        except Exception:
            return JsonResponse({"error": "This file is not a valid image."}, status=400)
        uploaded.seek(0)
        attachment.file.save(uploaded.name, uploaded, save=False)
        attachment.save()
        url = reverse("experiments:attachment_download", args=[experiment.pk, attachment.pk]) + "?inline=1"
        return JsonResponse({"url": url, "name": attachment.original_name})


class EntryImageListView(LoginRequiredMixin, ExperimentAccessMixin, View):
    """The experiment's images that can be shown in an entry (JSON), newest first.
    Used by the figure board to reuse an image without uploading it again."""

    required_role = Role.EDITOR

    def get(self, request, pk):
        experiment = get_object_or_404(Experiment, pk=pk)
        images = [
            {"url": reverse("experiments:attachment_download", args=[experiment.pk, a.pk]) + "?inline=1",
             "name": a.original_name}
            for a in experiment.attachments.active().order_by("-uploaded_at")
            if a.is_previewable_image
        ]
        return JsonResponse({"images": images})


class AttachmentDownloadView(LoginRequiredMixin, ExperimentAccessMixin, View):
    """Send a file only to logged-in users. ?inline=1 displays safe images in the page."""

    def get(self, request, pk, child_pk):
        attachment = get_object_or_404(Attachment.objects.active(), experiment__is_deleted=False, experiment_id=pk, pk=child_pk)
        try:
            handle = attachment.file.open("rb")
        except FileNotFoundError:
            raise Http404("The file is missing from storage.")
        inline = request.GET.get("inline") == "1" and attachment.is_previewable_image
        return FileResponse(
            handle,
            as_attachment=not inline,
            filename=attachment.original_name,
            content_type=attachment.content_type,
        )


class AttachmentDeleteView(LoginRequiredMixin, ExperimentAccessMixin, View):
    required_role = Role.EDITOR
    template_name = "experiments/confirm_delete.html"

    def dispatch(self, request, *args, **kwargs):
        self.attachment = get_object_or_404(Attachment.objects.active(), experiment__is_deleted=False, experiment_id=kwargs["pk"], pk=kwargs["child_pk"])
        return super().dispatch(request, *args, **kwargs)

    def get(self, request, *args, **kwargs):
        return render(request, self.template_name, {
            "experiment": self.attachment.experiment,
            "object_label": f"file {self.attachment.original_name}",
            "preview": self.attachment.description,
            "note": "The file will disappear from the experiment and exports, but it stays in storage "
                    "with who deleted it and when.",
        })

    def post(self, request, *args, **kwargs):
        a = self.attachment
        a.is_deleted, a.deleted_at, a.deleted_by = True, timezone.now(), request.user
        a.save(update_fields=["is_deleted", "deleted_at", "deleted_by"])
        messages.success(request, f"File {a.original_name} deleted.")
        return redirect(f"{a.experiment.get_absolute_url()}#files")


class AttachmentBulkDeleteView(LoginRequiredMixin, ExperimentAccessMixin, View):
    """Delete several files at once (Lesly, 2026-12-21): the Files tab sends the ticked
    files (`ids`), this page lists them for one confirmation, then deletes them all.
    Same rule as one file: soft delete, with who and when."""

    required_role = Role.EDITOR
    template_name = "experiments/confirm_delete.html"
    MAX_FILES = 500

    def files(self, request, pk):
        source = request.POST if request.method == "POST" else request.GET
        ids = [int(i) for i in source.getlist("ids") if str(i).isdigit()][: self.MAX_FILES]
        return list(Attachment.objects.active().filter(experiment__is_deleted=False, experiment_id=pk, pk__in=ids)
                    .order_by("original_name", "pk"))

    def get(self, request, pk):
        experiment = get_object_or_404(Experiment, pk=pk)
        files = self.files(request, pk)
        if not files:
            messages.info(request, "No file selected: tick the files to delete first.")
            return redirect(f"{experiment.get_absolute_url()}#files")
        return render(request, self.template_name, {
            "experiment": experiment,
            "object_label": f"{len(files)} file{'s' if len(files) != 1 else ''}",
            "items": files,
            "note": "The files will disappear from the experiment and exports, but they stay in storage "
                    "with who deleted them and when.",
        })

    def post(self, request, pk):
        experiment = get_object_or_404(Experiment, pk=pk)
        files = self.files(request, pk)
        now = timezone.now()
        for a in files:
            a.is_deleted, a.deleted_at, a.deleted_by = True, now, request.user
            a.save(update_fields=["is_deleted", "deleted_at", "deleted_by"])
        if files:
            messages.success(request, f"{len(files)} file{'s' if len(files) != 1 else ''} deleted.")
        else:
            messages.info(request, "No file deleted.")
        return redirect(f"{experiment.get_absolute_url()}#files")


class AttachmentUpdateView(ExperimentChildMixin, UpdateView):
    model = Attachment
    form_class = AttachmentEditForm
    template_name = "experiments/attachment_edit.html"

    def get_queryset(self):
        return super().get_queryset().active()

    @transaction.atomic
    def form_valid(self, form):
        if not form.has_changed():
            messages.info(self.request, "No changes to save.")
            return redirect(self.get_success_url())
        AttachmentRevision.snapshot(Attachment.objects.get(pk=self.object.pk), edited_by=self.request.user)
        form.instance.last_edited_at = timezone.now()
        messages.success(self.request, f"Information about {self.object.original_name} updated.")
        return super().form_valid(form)

    def get_success_url(self):
        return f"{self.object.experiment.get_absolute_url()}#files"


# ---------------------------------------------------------------------------
# Trash bin for experiments
# ---------------------------------------------------------------------------
# "Move to trash" only hides an experiment (is_deleted=True). It can be restored
# until it is deleted permanently, one by one or by emptying the trash. Only then
# are the rows removed from the database and the files removed from disk.


def delete_permanently(experiments):
    """Delete experiments with everything they contain, files on disk included."""
    experiments = list(experiments)
    files = [a.file for a in Attachment.objects.filter(experiment__in=experiments) if a.file]
    with transaction.atomic():
        # An entry can amend another entry, and that link is PROTECTed so that an
        # amended entry is never deleted by accident. Here every entry of these
        # experiments goes away, so we first cut those links, then delete.
        Entry.objects.filter(experiment__in=experiments).update(amends=None)
        for experiment in experiments:
            experiment.delete()  # cascades to samples, entries, files, revisions
        # Remove files only once the database deletion is committed: if it fails,
        # the rows are kept and their files must still exist.
        transaction.on_commit(lambda: [f.storage.delete(f.name) for f in files])
    return len(experiments)


class ExperimentMoveToTrashView(LoginRequiredMixin, ExperimentAccessMixin, View):
    required_role = Role.EDITOR
    template_name = "experiments/confirm_trash.html"

    def dispatch(self, request, *args, **kwargs):
        self.experiment = get_object_or_404(Experiment, pk=kwargs["pk"])  # active only
        return super().dispatch(request, *args, **kwargs)

    def get(self, request, *args, **kwargs):
        return render(request, self.template_name, {"experiment": self.experiment})

    def post(self, request, *args, **kwargs):
        self.experiment.move_to_trash(request.user)
        messages.success(request, f"{self.experiment.identifier} moved to the trash. You can restore it from there.")
        return redirect("experiments:list")


class TrashListView(LoginRequiredMixin, ListView):
    template_name = "experiments/trash.html"
    context_object_name = "experiments"

    def get_queryset(self):
        return (
            # Only experiments of projects where the user may restore them (editor or owner).
            visible(Experiment.all_objects.in_trash(), self.request.user, Role.EDITOR)
            .select_related("deleted_by", "responsible", "project")
            .annotate(
                entry_count=Count("entries", distinct=True),
                file_count=Count("attachments", distinct=True),
            )
            .order_by("-deleted_at")
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        # Projects where this user may delete for good (owner).
        owned = set(projects_for(self.request.user, Role.OWNER).values_list("pk", flat=True))
        context["owned_project_ids"] = {e.project_id for e in context["experiments"] if e.project_id in owned}
        return context


class TrashedExperimentMixin(LoginRequiredMixin, ExperimentAccessMixin):
    required_role = Role.EDITOR  # restore; deleting for good needs owner (below)

    def dispatch(self, request, *args, **kwargs):
        self.experiment = get_object_or_404(Experiment.all_objects.in_trash(), pk=kwargs["pk"])
        return super().dispatch(request, *args, **kwargs)


class ExperimentRestoreView(TrashedExperimentMixin, View):
    def post(self, request, *args, **kwargs):
        self.experiment.restore()
        messages.success(request, f"{self.experiment.identifier} restored.")
        return redirect(self.experiment.get_absolute_url())


class ExperimentDeletePermanentlyView(TrashedExperimentMixin, View):
    template_name = "experiments/confirm_trash.html"
    required_role = Role.OWNER

    def get(self, request, *args, **kwargs):
        return render(request, self.template_name, {"experiment": self.experiment, "permanent": True})

    def post(self, request, *args, **kwargs):
        label = str(self.experiment)
        delete_permanently([self.experiment])
        messages.success(request, f"{label} deleted permanently.")
        return redirect("experiments:trash")


class EmptyTrashView(LoginRequiredMixin, View):
    """Empties the trash of the projects the user owns; other projects' trash stays."""

    template_name = "experiments/confirm_trash.html"

    @staticmethod
    def deletable(request):
        return visible(Experiment.all_objects.in_trash(), request.user, Role.OWNER)

    def get(self, request, *args, **kwargs):
        experiments = self.deletable(request).order_by("identifier")
        if not experiments:
            return redirect("experiments:trash")
        return render(request, self.template_name, {"experiments": experiments, "empty_trash": True})

    def post(self, request, *args, **kwargs):
        n = delete_permanently(self.deletable(request))
        messages.success(request, f"Trash emptied: {n} experiment{'s' if n != 1 else ''} deleted permanently.")
        return redirect("experiments:trash")
