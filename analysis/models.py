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
