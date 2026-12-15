from django import forms

from experiments import uploads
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
        help_text=uploads.help_text("You can select several files, also very large ones."),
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
        too_big = uploads.too_big(files)
        if too_big:
            raise forms.ValidationError(f"Larger than {uploads.limit_label()}: {', '.join(too_big)}")
        return files

    def clean(self):
        data = super().clean()
        if not data.get("inputs") and not data.get("new_files") and not self.errors:
            raise forms.ValidationError("Choose at least one .nd2 file, or upload one.")
        if not data.get("multipage") and not data.get("per_channel"):
            raise forms.ValidationError("Choose at least one kind of TIFF output.")
        return data


from experiments.models import VIEWABLE_IMAGE_SUFFIXES


class ViewerUploadForm(forms.Form):
    """Upload images (TIFF, PNG, JPEG, ...) straight into the viewer, without a conversion run."""

    files = MultipleFileField(
        label="Images", help_text=uploads.help_text("TIFF, PNG, JPEG, BMP or WebP. You can select several files."),
    )
    category = forms.ChoiceField(choices=Attachment.Category.choices, initial=Attachment.Category.IMAGE)
    description = forms.CharField(required=False, max_length=300)

    def clean_files(self):
        files = self.cleaned_data["files"]
        wrong = [f.name for f in files if not f.name.lower().endswith(VIEWABLE_IMAGE_SUFFIXES)]
        if wrong:
            raise forms.ValidationError(f"The viewer shows TIFF, PNG, JPEG, BMP and WebP images only: {', '.join(wrong)}")
        too_big = uploads.too_big(files)
        if too_big:
            raise forms.ValidationError(f"Larger than {uploads.limit_label()}: {', '.join(too_big)}")
        return files
