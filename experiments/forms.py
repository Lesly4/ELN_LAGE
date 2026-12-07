from django import forms
from django.conf import settings
from django.urls import reverse

from .models import Attachment, Entry, Experiment, Sample
from .richtext import is_empty, sanitize


class BootstrapMixin:
    """Adds Bootstrap CSS classes to every widget so templates stay simple."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            widget = field.widget
            if isinstance(widget, forms.CheckboxSelectMultiple):
                continue
            css = "form-select" if isinstance(widget, forms.Select) else "form-control"
            widget.attrs.setdefault("class", css)


class ExperimentForm(BootstrapMixin, forms.ModelForm):
    class Meta:
        model = Experiment
        fields = [
            "identifier", "title", "summary", "objective", "hypothesis", "status",
            "responsible", "start_date", "end_date", "location",
        ]
        widgets = {
            "identifier": forms.TextInput(attrs={"placeholder": "Automatic (EXP-YYYY-NNNN)", "autocomplete": "off"}),
            "start_date": forms.DateInput(attrs={"type": "date"}),
            "end_date": forms.DateInput(attrs={"type": "date"}),
            "summary": forms.Textarea(attrs={"rows": 2}),
            "objective": forms.Textarea(attrs={"rows": 3}),
            "hypothesis": forms.Textarea(attrs={"rows": 2}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            self.fields["identifier"].help_text = (
                "Changing it is possible, but PDFs, labels or papers that already "
                "cite the old ID will no longer match."
            )

    def clean_identifier(self):
        """Any identifier the experimentalist wants, as long as it is unique.

        Leading/trailing spaces are removed and inner runs of spaces collapsed.
        Uniqueness ignores upper/lower case ("huh7-01" = "HUH7-01") and includes
        experiments in the trash, which may be restored.
        """
        value = " ".join((self.cleaned_data.get("identifier") or "").split())
        if not value:
            if self.instance.pk:  # editing: keep the current ID rather than generating a new one
                return self.instance.identifier
            return ""  # creating: Experiment.save() generates EXP-YYYY-NNNN
        if any(ord(ch) < 32 for ch in value):
            raise forms.ValidationError("The identifier cannot contain control characters.")
        taken = Experiment.all_objects.filter(identifier__iexact=value).exclude(pk=self.instance.pk).first()
        if taken:
            where = " (it is in the trash)" if taken.is_deleted else ""
            raise forms.ValidationError(f"{taken.identifier} is already used by \"{taken.title}\"{where}.")
        return value

    def validate_unique(self):
        # The default check uses Experiment.objects, which hides trashed experiments;
        # clean_identifier() already checked all of them (all_objects).
        exclude = self._get_validation_exclusions()
        exclude.add("identifier")
        try:
            self.instance.validate_unique(exclude=exclude)
        except forms.ValidationError as error:
            self._update_errors(error)

    def clean(self):
        cleaned = super().clean()
        start, end = cleaned.get("start_date"), cleaned.get("end_date")
        if start and end and end < start:
            self.add_error("end_date", "The end date cannot be before the start date.")
        return cleaned


class SampleForm(BootstrapMixin, forms.ModelForm):
    class Meta:
        model = Sample
        fields = ["label", "sample_type", "condition", "description"]
        widgets = {"description": forms.Textarea(attrs={"rows": 2})}

    def __init__(self, *args, experiment=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.experiment = experiment

    def clean_label(self):
        # The database also enforces this; checking here gives a friendly message.
        label = self.cleaned_data["label"]
        others = self.experiment.samples.exclude(pk=self.instance.pk) if self.experiment else None
        if others is not None and others.filter(label=label).exists():
            raise forms.ValidationError("This experiment already has a sample with this label.")
        return label


class EntryForm(BootstrapMixin, forms.ModelForm):
    class Meta:
        model = Entry
        fields = ["entry_type", "occurred_at", "content", "samples", "amends"]
        widgets = {
            "occurred_at": forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"),
            # data-richtext: static/js/richtext.js replaces it with the formatting editor.
            "content": forms.Textarea(attrs={"rows": 5, "data-richtext": "1"}),
            "samples": forms.CheckboxSelectMultiple,
        }

    def __init__(self, *args, experiment, **kwargs):
        super().__init__(*args, **kwargs)
        # Only offer samples and entries that belong to THIS experiment.
        self.fields["samples"].queryset = experiment.samples.all()
        # An entry cannot amend itself or a deleted entry.
        self.fields["amends"].queryset = experiment.entries.active().exclude(pk=self.instance.pk)
        self.fields["amends"].required = False
        # Where the editor's image button sends pictures (see richtext.js).
        self.fields["content"].widget.attrs["data-image-upload-url"] = reverse(
            "experiments:entry_image_upload", args=[experiment.pk]
        )

    def clean_content(self):
        # Never trust HTML from the browser: keep only what the toolbar can produce.
        content = sanitize(self.cleaned_data.get("content", ""))
        if is_empty(content):
            raise forms.ValidationError("Please write something in the entry.")
        return content


class EntryEditForm(EntryForm):
    """Same fields as EntryForm, plus an optional reason stored in the history."""

    reason = forms.CharField(
        required=False,
        max_length=300,
        label="Reason for the change",
        help_text="Optional, saved in the history, e.g. 'typo' or 'wrong concentration'.",
        widget=forms.TextInput(attrs={"class": "form-control"}),
    )


class DeleteForm(forms.Form):
    reason = forms.CharField(
        required=False, max_length=300, label="Reason (optional)",
        widget=forms.TextInput(attrs={"class": "form-control"}),
    )


class MultipleFileInput(forms.ClearableFileInput):
    allow_multiple_selected = True


class MultipleFileField(forms.FileField):
    """A file field that accepts several files at once (pattern from the Django docs)."""

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("widget", MultipleFileInput(attrs={"class": "form-control"}))
        super().__init__(*args, **kwargs)

    def clean(self, data, initial=None):
        single_clean = super().clean
        if isinstance(data, (list, tuple)):
            return [single_clean(d, initial) for d in data]
        return [single_clean(data, initial)]


class AttachmentUploadForm(BootstrapMixin, forms.Form):
    files = MultipleFileField(label="Files", help_text=f"You can select several files. Max {settings.ELN_MAX_UPLOAD_MB} MB each.")
    category = forms.ChoiceField(choices=Attachment.Category.choices, initial=Attachment.Category.IMAGE)
    description = forms.CharField(required=False, max_length=300)
    entry = forms.ModelChoiceField(queryset=Entry.objects.none(), required=False,
                                   label="Link to entry", help_text="Optional.")

    def __init__(self, *args, experiment, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["entry"].queryset = experiment.entries.active()

    def clean_files(self):
        files = self.cleaned_data["files"]
        limit = settings.ELN_MAX_UPLOAD_MB * 1024 * 1024
        too_big = [f.name for f in files if f.size > limit]
        if too_big:
            raise forms.ValidationError(f"Larger than {settings.ELN_MAX_UPLOAD_MB} MB: {', '.join(too_big)}")
        return files


class AttachmentEditForm(BootstrapMixin, forms.ModelForm):
    """Edit what we say ABOUT a file. The file itself, its name and checksum stay fixed:
    to change the content, upload a new file (the checksum then changes too)."""

    class Meta:
        model = Attachment
        fields = ["category", "description", "entry"]

    def __init__(self, *args, experiment, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["entry"].queryset = experiment.entries.active()
        self.fields["entry"].label = "Linked entry"
