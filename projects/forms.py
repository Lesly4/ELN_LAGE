from django import forms

from experiments.forms import BootstrapMixin
from experiments.identifiers import clean_free_identifier

from .models import Project


class ProjectForm(BootstrapMixin, forms.ModelForm):
    class Meta:
        model = Project
        fields = ["identifier", "title", "description", "aims", "status", "responsible",
                  "start_date", "end_date", "funding"]
        widgets = {
            "identifier": forms.TextInput(attrs={"placeholder": "Automatic (PRJ-YYYY-NNN)", "autocomplete": "off"}),
            "description": forms.Textarea(attrs={"rows": 3}),
            "aims": forms.Textarea(attrs={"rows": 3}),
            "start_date": forms.DateInput(attrs={"type": "date"}),
            "end_date": forms.DateInput(attrs={"type": "date"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            self.fields["identifier"].help_text = (
                "Changing it is possible, but documents that already cite the old ID will no longer match."
            )

    def clean_identifier(self):
        return clean_free_identifier(self.cleaned_data.get("identifier"), self.instance, Project.objects.all())

    def validate_unique(self):
        # clean_identifier() already checked the identifier, ignoring upper/lower case.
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
