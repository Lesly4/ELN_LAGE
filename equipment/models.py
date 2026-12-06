"""Equipment and instruments, and how they were used in experiments.

Equipment        a lab catalogue, shared by all experiments (the "what")
EquipmentUsage   one piece of equipment used in one experiment (the "how")
EquipmentSetting one setting of that use: name, value, unit (e.g. z-step 0.5 µm)

Experiment 1 ---- * EquipmentUsage * ---- 1 Equipment
EquipmentUsage 1 ---- * EquipmentSetting
"""

from django.conf import settings
from django.db import models
from django.urls import reverse


class Equipment(models.Model):
    class Category(models.TextChoices):
        MICROSCOPE = "microscope", "Microscope"
        IMAGING = "imaging", "Other imaging system"
        SPECTROMETER = "spectrometer", "Spectrometer / plate reader"
        CYTOMETER = "cytometer", "Flow cytometer"
        THERMOCYCLER = "thermocycler", "Thermocycler / qPCR"
        CENTRIFUGE = "centrifuge", "Centrifuge"
        INCUBATOR = "incubator", "Incubator / hood"
        BALANCE = "balance", "Balance / pipette"
        DOSIMETRY = "dosimetry", "Radiation source / dosimetry"
        COMPUTER = "computer", "Computer / software"
        OTHER = "other", "Other"

    name = models.CharField(
        max_length=150, unique=True,
        help_text="Short name used in the lab, e.g. 'Confocal C1Si (room 12)'.",
    )
    category = models.CharField(max_length=20, choices=Category.choices, default=Category.OTHER)
    manufacturer = models.CharField(max_length=100, blank=True)
    model = models.CharField("model", max_length=100, blank=True)
    serial_number = models.CharField(max_length=100, blank=True)
    inventory_number = models.CharField(
        "inventory / asset ID", max_length=100, blank=True,
        help_text="Identifier given by your institute, if any.",
    )
    location = models.CharField(max_length=150, blank=True, help_text="Lab, room or facility.")
    software = models.CharField(max_length=100, blank=True, help_text="Acquisition or control software.")
    software_version = models.CharField(max_length=50, blank=True)
    last_calibration = models.DateField("last calibration", null=True, blank=True)
    calibration_notes = models.TextField(blank=True)
    description = models.TextField(blank=True)
    in_service = models.BooleanField(
        default=True, help_text="Untick when the equipment is retired. It stays in old experiments.",
    )

    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+", editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]
        verbose_name_plural = "equipment"

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse("equipment:detail", kwargs={"pk": self.pk})

    @property
    def make_and_model(self):
        return " ".join(part for part in [self.manufacturer, self.model] if part)


class EquipmentUsage(models.Model):
    experiment = models.ForeignKey(
        "experiments.Experiment", on_delete=models.CASCADE, related_name="equipment_used",
    )
    # PROTECT: a catalogue item used by an experiment cannot be deleted,
    # otherwise old experiments would lose the information. Retire it instead.
    equipment = models.ForeignKey(Equipment, on_delete=models.PROTECT, related_name="usages")
    entry = models.ForeignKey(
        "experiments.Entry", on_delete=models.SET_NULL, null=True, blank=True, related_name="equipment_used",
        help_text="Optional: the notebook entry where it was used (e.g. the imaging day).",
    )
    purpose = models.CharField(
        max_length=200, blank=True, help_text="What it was used for, e.g. 'confocal imaging of the stained cells'.",
    )
    software_version = models.CharField(
        "software version used", max_length=50, blank=True,
        help_text="Only if different from the version in the catalogue.",
    )
    notes = models.TextField(blank=True)
    added_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+", editable=False)
    added_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["added_at"]

    def __str__(self):
        return f"{self.equipment} in {self.experiment.identifier}"

    @property
    def effective_software_version(self):
        return self.software_version or self.equipment.software_version


class EquipmentSetting(models.Model):
    """One instrument setting. Value is text, so '60x oil' or '0.5' both fit."""

    usage = models.ForeignKey(EquipmentUsage, on_delete=models.CASCADE, related_name="settings")
    name = models.CharField(max_length=100, help_text="e.g. Objective, Z-step, Laser power")
    value = models.CharField(max_length=100)
    unit = models.CharField(max_length=30, blank=True, help_text="e.g. µm, mW, °C. Leave empty if none.")

    class Meta:
        ordering = ["pk"]  # keep the order in which they were typed

    def __str__(self):
        return f"{self.name} = {self.value}{' ' + self.unit if self.unit else ''}"
