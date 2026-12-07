"""Free identifiers chosen by the experimentalist, shared by projects and experiments.

Rules: any text is accepted (spaces at the ends removed, inner runs of spaces
collapsed), it must be unique ignoring upper/lower case, and when left empty an
automatic one is generated, e.g. EXP-2026-0001 or PRJ-2026-001.
"""

import re

from django import forms


def next_identifier(queryset, prefix, width):
    """The next automatic identifier <prefix><number>.

    Only identifiers of the exact automatic form count, so a custom one such as
    "EXP-2026-pilot" cannot break the counter; an automatic ID that somebody
    already typed by hand is skipped.
    """
    numbers = [
        int(value.removeprefix(prefix))
        for value in queryset.filter(identifier__startswith=prefix).values_list("identifier", flat=True)
        if re.fullmatch(r"\d+", value.removeprefix(prefix))
    ]
    number = max(numbers, default=0) + 1
    while queryset.filter(identifier__iexact=f"{prefix}{number:0{width}d}").exists():
        number += 1
    return f"{prefix}{number:0{width}d}"


def safe_identifier(identifier, fallback):
    """The identifier made safe for folder and file names (it may contain
    spaces, slashes, quotes...): "HuH7 H2O2 / run #3" -> "HuH7_H2O2_run_3"."""
    return re.sub(r"[^A-Za-z0-9._-]+", "_", identifier or "").strip("._") or fallback


def clean_free_identifier(value, instance, queryset):
    """Form validation of a free identifier. Returns the cleaned value
    ("" = generate one) or raises forms.ValidationError.

    queryset must include everything that can hold an identifier, e.g.
    Experiment.all_objects (trashed experiments can be restored).
    """
    value = " ".join((value or "").split())
    if not value:
        # Editing: keep the current ID rather than generating a new one.
        return instance.identifier if instance.pk else ""
    if any(ord(ch) < 32 for ch in value):
        raise forms.ValidationError("The identifier cannot contain control characters.")
    taken = queryset.filter(identifier__iexact=value).exclude(pk=instance.pk).first()
    if taken:
        where = " (it is in the trash)" if getattr(taken, "is_deleted", False) else ""
        raise forms.ValidationError(f'{taken.identifier} is already used by "{taken.title}"{where}.')
    return value
