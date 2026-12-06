from django import forms

from experiments.forms import BootstrapMixin

from .models import Equipment, EquipmentSetting, EquipmentUsage


class EquipmentForm(BootstrapMixin, forms.ModelForm):
    class Meta:
        model = Equipment
        fields = [
            "name", "category", "manufacturer", "model", "serial_number", "inventory_number",
            "location", "software", "software_version", "last_calibration", "calibration_notes",
            "description", "in_service",
        ]
        widgets = {
            "last_calibration": forms.DateInput(attrs={"type": "date"}),
            "calibration_notes": forms.Textarea(attrs={"rows": 2}),
            "description": forms.Textarea(attrs={"rows": 3}),
            "in_service": forms.CheckboxInput(attrs={"class": "form-check-input"}),
        }


class EquipmentUsageForm(BootstrapMixin, forms.ModelForm):
    class Meta:
        model = EquipmentUsage
        fields = ["equipment", "purpose", "entry", "software_version", "notes"]
        widgets = {"notes": forms.Textarea(attrs={"rows": 2})}

    def __init__(self, *args, experiment=None, **kwargs):
        super().__init__(*args, **kwargs)
        # Only equipment in service can be chosen, plus the current one when editing.
        in_service = Equipment.objects.filter(in_service=True)
        if self.instance.pk:
            in_service = in_service | Equipment.objects.filter(pk=self.instance.equipment_id)
        self.fields["equipment"].queryset = in_service.distinct()
        self.fields["equipment"].help_text = "Not in the list? Add it to the equipment catalogue first."
        self.fields["entry"].queryset = experiment.entries.active() if experiment else self.fields["entry"].queryset.none()
        self.fields["entry"].required = False


class SettingForm(BootstrapMixin, forms.ModelForm):
    class Meta:
        model = EquipmentSetting
        fields = ["name", "value", "unit"]
        widgets = {
            "name": forms.TextInput(attrs={"placeholder": "e.g. Z-step"}),
            "value": forms.TextInput(attrs={"placeholder": "e.g. 0.5"}),
            "unit": forms.TextInput(attrs={"placeholder": "e.g. µm"}),
        }


# A formset = several copies of SettingForm in one page, one per setting row.
# "inline" means the rows belong to one EquipmentUsage (the parent object).
SettingFormSet = forms.inlineformset_factory(
    EquipmentUsage, EquipmentSetting, form=SettingForm, extra=0, can_delete=True,
)
