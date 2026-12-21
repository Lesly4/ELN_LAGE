"""Template hygiene: Django's {# ... #} comment only works on ONE line.

A {# that is closed on a later line is not a comment: the text is shown on
the page (this happened once in the Analysis tab). Multi-line comments must
use {% comment %} ... {% endcomment %}.
"""

import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase


class TemplateCommentTests(SimpleTestCase):
    def test_no_multiline_hash_comments(self):
        base = Path(settings.BASE_DIR)
        bad = []
        for path in base.rglob("*.html"):
            if ".venv" in path.parts or "node_modules" in path.parts or "static" in path.parts:
                continue
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if re.search(r"\{#(?!.*#\})", line):
                    bad.append(f"{path.relative_to(base)}:{number}")
        self.assertEqual(bad, [], "Use {% comment %} for comments longer than one line")
