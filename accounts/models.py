from django.contrib.auth.models import AbstractUser
from django.db import models


class User(AbstractUser):
    """The researcher using the ELN.

    Inherits username, first/last name, email, password, is_staff... from
    Django's AbstractUser. We only add what Django does not provide.
    """

    orcid = models.CharField(
        "ORCID iD",
        max_length=19,
        blank=True,
        help_text="Optional, format 0000-0000-0000-0000. Useful later for FAIR exports.",
    )

    def __str__(self):
        return self.get_full_name() or self.username
