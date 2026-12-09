"""Small presentation helpers used by the templates: {% load eln_extras %}."""

from django import template
from django.utils.safestring import mark_safe

from experiments.richtext import sanitize, to_text

register = template.Library()

# Bootstrap Icons names (https://icons.getbootstrap.com/) for each entry type.
ENTRY_ICONS = {
    "note": "bi-sticky",
    "protocol": "bi-list-check",
    "observation": "bi-eye",
    "result": "bi-graph-up",
    "interpretation": "bi-lightbulb",
    "deviation": "bi-exclamation-triangle",
}

STATUS_ICONS = {
    "planned": "bi-calendar-event",
    "in_progress": "bi-play-circle",
    "completed": "bi-check-circle",
    "abandoned": "bi-x-circle",
    # project statuses
    "active": "bi-play-circle",
    "on_hold": "bi-pause-circle",
    "archived": "bi-archive",
}


@register.filter
def entry_icon(entry_type):
    return ENTRY_ICONS.get(entry_type, "bi-dot")


@register.filter
def status_icon(status):
    return STATUS_ICONS.get(status, "bi-circle")


@register.filter
def rich(value):
    """Show formatted entry text. Cleaned again here (defence in depth), then
    marked safe so Django does not escape the allowed tags."""
    return mark_safe(sanitize(value))


@register.filter
def plain(value):
    return to_text(value)


@register.simple_tag
def static_v(path):
    """Like {% static %}, plus "?v=<last modification time>" for our own files.

    Browsers keep CSS/JS in their cache. After an update they could keep using
    the old copy (a new feature then seems "missing" until Ctrl+Shift+R). The
    version number changes whenever the file changes, so the browser fetches
    the new copy by itself.
    """
    import os

    from django.contrib.staticfiles import finders
    from django.templatetags.static import static

    url = static(path)
    found = finders.find(path)
    if found:
        url += f"?v={int(os.path.getmtime(found))}"
    return url
