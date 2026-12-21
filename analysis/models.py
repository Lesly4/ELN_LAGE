"""Analysis runs: a processing step applied to files of an experiment.

AnalysisRun     one execution of a workflow (e.g. ND2 -> TIFF), with its
                settings, software versions, status and log
AnalysisOutput  one file produced by a run, linked to the file it came from

Experiment 1 ---- * AnalysisRun * ---- * Attachment (inputs)
AnalysisRun 1 ---- * AnalysisOutput ---- 1 Attachment (the produced file)

Inputs and outputs are ordinary Attachments, so they have a SHA-256 checksum
and appear in the Files tab. The run records the provenance between them:
which file, processed how, with which software versions, by whom and when.
"""

from django.conf import settings
from django.db import models


class AnalysisRun(models.Model):
    class Workflow(models.TextChoices):
        ND2_TO_TIFF = "nd2_to_tiff", "Convert Nikon .nd2 to TIFF"
        REMOVE_SUBSTRATE = "remove_substrate", "Remove substrate slices"
        REMOVE_NEAR_SUBSTRATE = "remove_near_substrate", "Remove slices close to the substrate"
        COUNT_NUCLEI = "count_nuclei", "Count nuclei"

    class Status(models.TextChoices):
        SUCCESS = "success", "Finished"
        FAILED = "failed", "Failed"

    experiment = models.ForeignKey("experiments.Experiment", on_delete=models.CASCADE, related_name="analysis_runs")
    workflow = models.CharField(max_length=40, choices=Workflow.choices)
    status = models.CharField(max_length=20, choices=Status.choices)
    parameters = models.JSONField(default=dict, help_text="Settings used, as chosen in the form.")
    input_info = models.JSONField(default=dict, help_text="Metadata read from each input file.")
    software = models.JSONField(default=dict, help_text="Versions of the software that processed the data.")
    prior_steps = models.TextField(
        "steps done before, outside the ELN", blank=True,
        help_text="E.g. 'Denoise.ai in NIS-Elements 5.42 at the university'.",
    )
    notes = models.TextField(blank=True)
    log = models.TextField(blank=True)
    inputs = models.ManyToManyField("experiments.Attachment", related_name="analysis_inputs")
    entry = models.ForeignKey(
        "experiments.Entry", on_delete=models.SET_NULL, null=True, blank=True, related_name="analysis_runs",
        help_text="Notebook entry written automatically for this run.",
    )
    started_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    started_at = models.DateTimeField()
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-started_at"]

    def __str__(self):
        return f"{self.get_workflow_display()} ({self.started_at:%Y-%m-%d %H:%M})"

    def get_absolute_url(self):
        """The run's record: the viewer on its first TIFF with the (i) panel open.
        A failed run has no TIFF: its address is the conversion tool."""
        first = self.outputs.filter(file__is_deleted=False).first()
        if first:
            return f"{self.experiment.get_absolute_url()}?tool=viewer&view={first.file_id}&info=1#analysis"
        return f"{self.experiment.get_absolute_url()}?tool=convert#analysis"

    @property
    def duration_seconds(self):
        if self.finished_at:
            return (self.finished_at - self.started_at).total_seconds()
        return None


class AnalysisOutput(models.Model):
    class Kind(models.TextChoices):
        MULTIPAGE = "multipage", "All channels (multipage TIFF)"
        CHANNEL = "channel", "One channel (mono TIFF)"
        SUBSTACK = "substack", "Slices above the substrate"
        ABOVE = "above", "Slices far enough above the substrate"
        COUNT_TABLE = "count_table", "Nuclei count (CSV, one row per point)"
        COUNT_IMAGE = "count_image", "Nuclei count (PNG with numbered points)"
        COUNT_ROI = "count_roi", "Nuclei count (Fiji Multi-point .roi)"
        PROJECTION = "projection", "Z projection of chosen slices"

    run = models.ForeignKey(AnalysisRun, on_delete=models.CASCADE, related_name="outputs")
    file = models.ForeignKey("experiments.Attachment", on_delete=models.CASCADE, related_name="produced_by")
    source = models.ForeignKey(
        "experiments.Attachment", on_delete=models.SET_NULL, null=True, related_name="derived_outputs",
    )
    kind = models.CharField(max_length=20, choices=Kind.choices)
    channel = models.CharField(max_length=100, blank=True)
    position = models.PositiveIntegerField(null=True, blank=True, help_text="Multi-point index, from 1.")
    image_info = models.JSONField(default=dict, help_text="Shape, axes and pixel type of the written image.")

    class Meta:
        ordering = ["pk"]  # creation order: multipage file, then C1, C2...


class SubstrateMark(models.Model):
    """Step 2 of the TNT workflow: where the substrate (glass) starts in a z-stack.

    Tunnelling nanotubes float above the glass, so the slices of the substrate
    are removed before TNTs are counted. The experimentalist looks at the side
    view (XZ / YZ) of the membrane channel (WGA) and marks the first slice where
    the substrate becomes evident. Written in the lab book as start/total,
    e.g. 26/29: slices 26 to 29 are removed, slices 1 to 25 are kept.
    One mark per image; changing it keeps the time and person of the change.
    """

    experiment = models.ForeignKey("experiments.Experiment", on_delete=models.CASCADE, related_name="substrate_marks")
    file = models.OneToOneField("experiments.Attachment", on_delete=models.CASCADE, related_name="substrate_mark")
    substrate_start = models.PositiveIntegerField(help_text="First slice of the substrate, counted from 1.")
    total_slices = models.PositiveIntegerField()
    channel = models.CharField(max_length=100, blank=True, help_text="Channel looked at (e.g. WGA).")
    display = models.JSONField(default=dict, blank=True, help_text="Contrast and position used when marking.")
    notes = models.CharField(max_length=500, blank=True)
    marked_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    marked_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["file__original_name"]

    def __str__(self):
        return f"{self.file.original_name}: {self.ratio}"

    @property
    def ratio(self):
        """As written in the lab book: 26/29."""
        return f"{self.substrate_start}/{self.total_slices}"

    @property
    def kept(self):
        """Slices kept for the TNT analysis, e.g. "1–25" (empty if none)."""
        last = self.substrate_start - 1
        return f"1–{last}" if last >= 2 else ("1" if last == 1 else "")

    @property
    def removed(self):
        return f"{self.substrate_start}–{self.total_slices}" if self.substrate_start < self.total_slices else str(self.total_slices)


class NucleiCount(models.Model):
    """Step 5 of the TNT workflow: the nuclei counted on one image (Fiji: Multi-point tool).

    The experimentalist chooses a few slices of the Hoechst stack, a Z projection
    (Max, Sum, ...), and clicks each nucleus. Cells cut by the edge of the image
    (seen on the membrane channel) can be marked "excluded": they are kept in the
    record but not counted. One count per image; it can be reopened and changed.
    Each save also makes an AnalysisRun with the files (CSV, PNG, .roi).
    """

    experiment = models.ForeignKey("experiments.Experiment", on_delete=models.CASCADE, related_name="nuclei_counts")
    file = models.OneToOneField("experiments.Attachment", on_delete=models.CASCADE, related_name="nuclei_count",
                                help_text="The nuclei (Hoechst) stack the points were clicked on.")
    channel = models.PositiveIntegerField(default=0, help_text="Channel of `file` used (0 for a one-channel file).")
    membrane = models.ForeignKey("experiments.Attachment", on_delete=models.SET_NULL, null=True, blank=True,
                                 related_name="+", help_text="Membrane image shown next to it (TRITC / WGA).")
    membrane_channel = models.PositiveIntegerField(null=True, blank=True)
    slices = models.JSONField(default=list, help_text="Slices merged, counted from 1.")
    projection = models.CharField(max_length=20, default="max")
    display = models.JSONField(default=dict, blank=True, help_text="Contrast used while counting.")
    points = models.JSONField(default=list, help_text='[{"x": px, "y": px, "excluded": bool}] in click order.')
    counted = models.PositiveIntegerField(default=0)
    excluded = models.PositiveIntegerField(default=0)
    notes = models.CharField(max_length=500, blank=True)
    run = models.ForeignKey(AnalysisRun, on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
                            help_text="The last save (its files: CSV, PNG, .roi).")
    counted_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    counted_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["file__original_name"]

    def __str__(self):
        return f"{self.file.original_name}: {self.counted} nuclei"
