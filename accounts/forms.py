"""Self-service sign-up. Anyone can create an account; they see a project
only once an owner has added them (or invited their email address)."""

from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import UserCreationForm

from experiments.forms import BootstrapMixin


class SignUpForm(BootstrapMixin, UserCreationForm):
    class Meta(UserCreationForm.Meta):
        model = get_user_model()
        fields = ["first_name", "last_name", "email", "username"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ("first_name", "last_name", "email"):
            self.fields[name].required = True
        self.fields["email"].help_text = ("Use the address your colleagues know: project owners add people by email. "
                                          "We send you a link to confirm it.")
        self.fields["username"].help_text = "What you type to log in. Letters, digits and @ . + - _ only."
        # UserCreationForm (Django 5.1+) may offer a "usable password" switch: not for self sign-up.
        self.fields.pop("usable_password", None)

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        if get_user_model().objects.filter(email__iexact=email, is_active=True).exists():
            raise forms.ValidationError("An account with this email address already exists. "
                                        "Log in instead.")
        return email
