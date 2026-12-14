from django import forms
from django.conf import settings

from experiments.forms import MultipleFileField
from experiments.models import Attachment


def nd2_files(experiment):
    """The experiment's .nd2 files that can be converted."""
    return experiment.attachments.active().filter(original_name__iendswith=".nd2").order_by("-uploaded_at")


class Nd2ToTiffForm(forms.Form):
    inputs = forms.ModelMultipleChoiceField(
        queryset=Attachment.objects.none(), required=False, widget=forms.CheckboxSelectMultiple,
        label="Files already in this experiment",
    )
    new_files = MultipleFileField(
        required=False, label="Or upload new .nd2 files",
        help_text=f"You can select several files. Max {settings.ELN_MAX_UPLOAD_MB} MB each "
                  "(an administrator can raise this with ELN_MAX_UPLOAD_MB).",
    )
    multipage = forms.BooleanField(
        required=False, initial=True, label="One multipage TIFF per image",
        help_text="All channels and z-slices together (“keep original channel combination”).",
    )
    per_channel = forms.BooleanField(
        required=False, initial=True, label="One mono TIFF per channel",
        help_text="“Mono image for each channel”: easier to analyse one stain at a time.",
    )
    prior_steps = forms.CharField(
        required=False, label="Steps done before, outside the ELN", widget=forms.Textarea(attrs={"rows": 2}),
        help_text="E.g. “Denoise.ai in NIS-Elements at the university”. Recorded with the run.",
    )
    notes = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 2}))
    add_entry = forms.BooleanField(
        required=False, initial=True, label="Write a notebook entry about this conversion",
    )

    def __init__(self, *args, experiment, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["inputs"].queryset = nd2_files(experiment)
        for name in ("prior_steps", "notes"):
            self.fields[name].widget.attrs["class"] = "form-control"
        for name in ("inputs", "multipage", "per_channel", "add_entry"):
            self.fields[name].widget.attrs["class"] = "form-check-input"

    def clean_new_files(self):
        files = [f for f in self.cleaned_data["new_files"] if f]
        wrong = [f.name for f in files if not f.name.lower().endswith(".nd2")]
        if wrong:
            raise forms.ValidationError(f"Only .nd2 files can be converted: {', '.join(wrong)}")
        limit = settings.ELN_MAX_UPLOAD_MB * 1024 * 1024
        too_big = [f.name for f in files if f.size > limit]
        if too_big:
            raise forms.ValidationError(f"Larger than {settings.ELN_MAX_UPLOAD_MB} MB: {', '.join(too_big)}")
        return files

    def clean(self):
        data = super().clean()
        if not data.get("inputs") and not data.get("new_files") and not self.errors:
            raise forms.ValidationError("Choose at least one .nd2 file, or upload one.")
        if not data.get("multipage") and not data.get("per_channel"):
            raise forms.ValidationError("Choose at least one kind of TIFF output.")
        return data
