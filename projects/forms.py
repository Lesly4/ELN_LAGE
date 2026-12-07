from django import forms

from experiments.forms import BootstrapMixin
from experiments.identifiers import clean_free_identifier


from .models import Project, ProjectMembership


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


class MemberAddForm(BootstrapMixin, forms.Form):
    """Add a person by email address and choose their role.

    The view decides what happens: an existing account joins at once,
    an unknown address gets an invitation that waits for sign-up.
    """

    email = forms.EmailField(label="Email address",
                             help_text="The address they use (or will use) for their ELN account.")
    role = forms.ChoiceField(choices=ProjectMembership.Role.choices, initial=ProjectMembership.Role.EDITOR,
                             help_text="Viewer: reads only. Editor: also writes. Owner: also manages the project and its members.")

    def __init__(self, *args, project=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.project = project

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        if self.project.memberships.filter(user__email__iexact=email).exists():
            raise forms.ValidationError("This person is already a member of the project.")
        return email
