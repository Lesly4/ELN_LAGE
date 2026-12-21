"""Data model of the ELN MVP.

Experiment  1 ---- * Sample   (what was studied: cells, tissue, phantom...)
Experiment  1 ---- * Entry    (dated log: observations, results, deviations...)
Entry       * ---- * Sample   (an entry can concern some samples only)
Entry       0..1 -- * Entry   (an entry can amend an earlier one)
"""

import hashlib
import mimetypes
import uuid
from pathlib import PurePath

from django.conf import settings
from django.db import models
from django.urls import reverse
from django.utils import timezone

from .identifiers import next_identifier, safe_identifier


class ExperimentQuerySet(models.QuerySet):
    def active(self):
        return self.filter(is_deleted=False)

    def in_trash(self):
        return self.filter(is_deleted=True)


class ActiveExperimentManager(models.Manager.from_queryset(ExperimentQuerySet)):
    """Default manager: experiments in the trash are invisible to the rest of the app."""

    def get_queryset(self):
        return super().get_queryset().filter(is_deleted=False)


class Experiment(models.Model):
    """General information about one experiment (section A of the brief)."""

    class Status(models.TextChoices):
        PLANNED = "planned", "Planned"
        IN_PROGRESS = "in_progress", "In progress"
        COMPLETED = "completed", "Completed"
        ABANDONED = "abandoned", "Abandoned"

    identifier = models.CharField(
        max_length=50,
        unique=True,
        blank=True,
        help_text="Your own ID for this experiment (e.g. HUH7-H2O2-03). "
                  "Leave empty to get one automatically, e.g. EXP-2026-0001.",
    )
    # Every experiment is filed in a project (like a file in a folder).
    # PROTECT: a project that still holds experiments cannot be deleted.
    project = models.ForeignKey(
        "projects.Project",
        on_delete=models.PROTECT,
        related_name="experiments",
        help_text="The project this experiment belongs to.",
    )
    title = models.CharField(max_length=200)
    summary = models.TextField("short description", blank=True)
    objective = models.TextField(
        "objective / rationale", blank=True, help_text="Why is this experiment done?"
    )
    hypothesis = models.TextField(blank=True)
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.PLANNED
    )
    start_date = models.DateField(default=timezone.localdate)
    end_date = models.DateField(null=True, blank=True)
    location = models.CharField(
        max_length=200, blank=True, help_text="Lab, room or facility."
    )

    # Provenance: who is responsible, who created the record, and when.
    responsible = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,  # never silently delete experiments with a user
        related_name="experiments_responsible",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="experiments_created",
        editable=False,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    # Trash bin: a "deleted" experiment is only hidden until the trash is emptied.
    is_deleted = models.BooleanField("in trash", default=False, db_index=True, editable=False)
    deleted_at = models.DateTimeField(null=True, blank=True, editable=False)
    deleted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True,
        related_name="+", editable=False,
    )

    # The first manager is the default one: Experiment.objects never shows trashed
    # experiments, so lists, detail pages and exports ignore them automatically.
    objects = ActiveExperimentManager()
    all_objects = ExperimentQuerySet.as_manager()  # everything, trash included

    class Meta:
        ordering = ["-start_date", "-created_at"]

    def __str__(self):
        return f"{self.identifier} {self.title}"

    def get_absolute_url(self):
        return reverse("experiments:detail", kwargs={"pk": self.pk})

    def save(self, *args, **kwargs):
        if not self.identifier:
            self.identifier = self._next_identifier()
        super().save(*args, **kwargs)

    def _next_identifier(self):
        # Simple per-year counter. Good enough for one lab on SQLite; with many
        # concurrent users we would need a database sequence (see guide).
        year = self.start_date.year if self.start_date else timezone.localdate().year
        # all_objects: an identifier held by a trashed experiment is never reused.
        return next_identifier(Experiment.all_objects.all(), f"EXP-{year}-", 4)

    @property
    def safe_identifier(self):
        """The identifier made safe for folder and file names."""
        return safe_identifier(self.identifier, f"experiment-{self.pk}")

    def move_to_trash(self, user):
        self.is_deleted, self.deleted_at, self.deleted_by = True, timezone.now(), user
        # updated_at is not listed, so moving to trash does not count as an edit.
        self.save(update_fields=["is_deleted", "deleted_at", "deleted_by"])

    def restore(self):
        self.is_deleted, self.deleted_at, self.deleted_by = False, None, None
        self.save(update_fields=["is_deleted", "deleted_at", "deleted_by"])


class Sample(models.Model):
    """A sample or condition studied in an experiment (e.g. 'CTRL 1 h')."""

    experiment = models.ForeignKey(
        Experiment, on_delete=models.CASCADE, related_name="samples"
    )
    label = models.CharField(max_length=100, help_text="Short label, e.g. S1 or CTRL-1h.")
    sample_type = models.CharField(
        max_length=100, blank=True, help_text="e.g. cell line HuH7, tissue, phantom."
    )
    condition = models.CharField(
        max_length=200, blank=True, help_text="Treatment or condition, e.g. H2O2 800 µM, 1 h."
    )
    description = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["label"]
        constraints = [
            models.UniqueConstraint(
                fields=["experiment", "label"], name="unique_sample_label_per_experiment"
            )
        ]

    def __str__(self):
        return self.label


class EntryQuerySet(models.QuerySet):
    def active(self):
        """Entries that have not been deleted (what users normally see)."""
        return self.filter(is_deleted=False)


class Entry(models.Model):
    """One dated notebook entry.

    Entries can be edited and deleted, but nothing is lost:
    - each edit first saves the previous version as an EntryRevision;
    - deleting only marks the entry as deleted (a "soft delete").
    A correction can also be written as a new entry that `amends` an old one.
    """

    class EntryType(models.TextChoices):
        NOTE = "note", "Note"
        PROTOCOL = "protocol", "Protocol step"
        OBSERVATION = "observation", "Observation (raw)"
        RESULT = "result", "Result (measured)"
        INTERPRETATION = "interpretation", "Interpretation"
        DEVIATION = "deviation", "Deviation / problem"

    experiment = models.ForeignKey(
        Experiment, on_delete=models.CASCADE, related_name="entries"
    )
    entry_type = models.CharField(
        max_length=20, choices=EntryType.choices, default=EntryType.NOTE
    )
    content = models.TextField()
    samples = models.ManyToManyField(Sample, blank=True, related_name="entries")
    amends = models.ForeignKey(
        "self",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="amendments",
        help_text="Earlier entry that this entry corrects.",
    )

    # Two different times: when it happened in the lab vs when it was typed.
    occurred_at = models.DateTimeField(
        default=timezone.now, help_text="When the event happened in the lab."
    )
    recorded_at = models.DateTimeField(auto_now_add=True)
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, editable=False
    )
    last_edited_at = models.DateTimeField(null=True, blank=True, editable=False)

    # Soft delete: the row stays in the database, hidden from normal views.
    is_deleted = models.BooleanField(default=False, editable=False)
    deleted_at = models.DateTimeField(null=True, blank=True, editable=False)
    deleted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True,
        related_name="+", editable=False,
    )
    deletion_reason = models.CharField(max_length=300, blank=True, editable=False)

    objects = EntryQuerySet.as_manager()

    class Meta:
        ordering = ["occurred_at", "recorded_at"]
        verbose_name_plural = "entries"

    def __str__(self):
        # localtime(): show the time in the lab's time zone, not in UTC.
        return f"{self.get_entry_type_display()} ({timezone.localtime(self.occurred_at):%Y-%m-%d %H:%M})"


class EntryRevision(models.Model):
    """A snapshot of an entry BEFORE one edit: what it said, and who changed it."""

    entry = models.ForeignKey(Entry, on_delete=models.CASCADE, related_name="revisions")
    # Copy of the entry's previous values
    entry_type = models.CharField(max_length=20, choices=Entry.EntryType.choices)
    occurred_at = models.DateTimeField()
    content = models.TextField()
    sample_labels = models.CharField(max_length=500, blank=True)
    # Who replaced this version, when and why
    edited_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    edited_at = models.DateTimeField(auto_now_add=True)
    reason = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ["-edited_at"]

    def __str__(self):
        return f"Revision of entry {self.entry_id} ({self.edited_at:%Y-%m-%d %H:%M})"

    @classmethod
    def snapshot(cls, entry, edited_by, reason=""):
        """Save the current database values of `entry` as a revision."""
        return cls.objects.create(
            entry=entry,
            entry_type=entry.entry_type,
            occurred_at=entry.occurred_at,
            content=entry.content,
            sample_labels=", ".join(entry.samples.values_list("label", flat=True)),
            edited_by=edited_by,
            reason=reason,
        )


def attachment_upload_path(instance, filename):
    """Where the file is stored inside MEDIA_ROOT.

    attachments/EXP-2026-0001/3f2c..._image.png : one folder per experiment,
    and a random prefix so two files with the same name never overwrite each other.
    """
    safe_name = PurePath(filename).name
    return f"attachments/{instance.experiment.safe_identifier}/{uuid.uuid4().hex[:12]}_{safe_name}"


class AttachmentQuerySet(models.QuerySet):
    def active(self):
        return self.filter(is_deleted=False)


# Images the Analysis tab viewer can show. TIFF keeps z-stacks, channels and
# 16-bit values; the others are ordinary 8-bit pictures (screenshots, exports).
VIEWABLE_IMAGE_SUFFIXES = (".tif", ".tiff", ".png", ".jpg", ".jpeg", ".bmp", ".webp")


class Attachment(models.Model):
    """A file supporting an experiment: raw data, image, protocol PDF, script..."""

    class Category(models.TextChoices):
        RAW_DATA = "raw_data", "Raw data"
        PROCESSED = "processed", "Processed data"
        IMAGE = "image", "Image / micrograph"
        PROTOCOL = "protocol", "Protocol / document"
        ANALYSIS = "analysis", "Analysis script / notebook"
        OTHER = "other", "Other"

    experiment = models.ForeignKey(Experiment, on_delete=models.CASCADE, related_name="attachments")
    entry = models.ForeignKey(
        Entry, on_delete=models.SET_NULL, null=True, blank=True, related_name="attachments",
        help_text="Optional: the notebook entry this file belongs to.",
    )
    file = models.FileField(upload_to=attachment_upload_path)
    category = models.CharField(max_length=20, choices=Category.choices, default=Category.OTHER)
    description = models.CharField(max_length=300, blank=True)

    # File metadata, computed automatically at upload (useful for FAIR exports).
    original_name = models.CharField(max_length=255, editable=False)
    size = models.PositiveBigIntegerField("size (bytes)", editable=False)
    content_type = models.CharField(max_length=100, blank=True, editable=False)
    sha256 = models.CharField("SHA-256 checksum", max_length=64, editable=False)

    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+", editable=False)
    uploaded_at = models.DateTimeField(auto_now_add=True)
    last_edited_at = models.DateTimeField(null=True, blank=True, editable=False)

    # Soft delete, as for entries: the file stays on disk.
    is_deleted = models.BooleanField(default=False, editable=False)
    deleted_at = models.DateTimeField(null=True, blank=True, editable=False)
    deleted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="+", editable=False
    )

    objects = AttachmentQuerySet.as_manager()

    class Meta:
        ordering = ["-uploaded_at"]

    def __str__(self):
        return self.original_name

    # Image types the browser may display directly. SVG is excluded on purpose:
    # it can contain JavaScript.
    PREVIEWABLE_TYPES = {"image/png", "image/jpeg", "image/gif", "image/webp"}

    @property
    def is_previewable_image(self):
        return self.content_type in self.PREVIEWABLE_TYPES

    @property
    def is_nd2(self):
        """A Nikon microscope file that the Analysis tab can convert to TIFF."""
        return self.original_name.lower().endswith(".nd2")

    @property
    def is_tiff(self):
        return self.original_name.lower().endswith((".tif", ".tiff"))

    @property
    def is_viewable_image(self):
        """An image that the Analysis tab viewer can show (TIFF, PNG, JPEG, ...)."""
        return self.original_name.lower().endswith(VIEWABLE_IMAGE_SUFFIXES)

    def fill_metadata(self, uploaded_file):
        """Compute name, size, type and SHA-256 by reading the upload in chunks
        (so a 2 GB file never has to fit in memory)."""
        digest = hashlib.sha256()
        for chunk in uploaded_file.chunks():
            digest.update(chunk)
        uploaded_file.seek(0)
        self.original_name = PurePath(uploaded_file.name).name
        self.size = uploaded_file.size
        # Guess the type from the extension, not from what the browser claims.
        self.content_type = mimetypes.guess_type(self.original_name)[0] or "application/octet-stream"
        self.sha256 = digest.hexdigest()


class AttachmentRevision(models.Model):
    """The information about a file BEFORE one edit (the file content never changes)."""

    attachment = models.ForeignKey(Attachment, on_delete=models.CASCADE, related_name="revisions")
    category = models.CharField(max_length=20, choices=Attachment.Category.choices)
    description = models.CharField(max_length=300, blank=True)
    entry_label = models.CharField(max_length=100, blank=True, help_text="Linked entry at that time.")
    edited_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    edited_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-edited_at"]

    @classmethod
    def snapshot(cls, attachment, edited_by):
        entry = attachment.entry
        label = f"{entry.get_entry_type_display()} {timezone.localtime(entry.occurred_at):%Y-%m-%d %H:%M}" if entry else ""
        return cls.objects.create(
            attachment=attachment, category=attachment.category, description=attachment.description,
            entry_label=label, edited_by=edited_by,
        )
