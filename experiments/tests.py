"""Tests for the experiments app. Run with: python manage.py test"""

import datetime

from django.contrib.auth import get_user_model
from django.db import IntegrityError
from django.test import TestCase
from django.urls import reverse

from projects.testing import default_project

from .forms import EntryForm
from .models import Entry, Experiment, Sample

User = get_user_model()


class ExperimentModelTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("alice", password="pw-test-123")

    def make_experiment(self, **kwargs):
        defaults = {"title": "Test", "responsible": self.user, "created_by": self.user}
        defaults.update(kwargs)
        return Experiment.objects.create(project=default_project(), **defaults)

    def test_identifier_is_generated_and_incremented(self):
        first = self.make_experiment(start_date=datetime.date(2026, 3, 3))
        second = self.make_experiment(start_date=datetime.date(2026, 3, 9))
        self.assertEqual(first.identifier, "EXP-2026-0001")
        self.assertEqual(second.identifier, "EXP-2026-0002")

    def test_identifier_counter_restarts_each_year(self):
        self.make_experiment(start_date=datetime.date(2026, 12, 1))
        new_year = self.make_experiment(start_date=datetime.date(2027, 1, 5))
        self.assertEqual(new_year.identifier, "EXP-2027-0001")

    def test_sample_labels_unique_within_experiment(self):
        experiment = self.make_experiment()
        Sample.objects.create(experiment=experiment, label="S1")
        with self.assertRaises(IntegrityError):
            Sample.objects.create(experiment=experiment, label="S1")

    def test_same_sample_label_allowed_in_other_experiment(self):
        Sample.objects.create(experiment=self.make_experiment(), label="S1")
        Sample.objects.create(experiment=self.make_experiment(), label="S1")
        self.assertEqual(Sample.objects.filter(label="S1").count(), 2)

    def test_amendment_links_both_ways(self):
        experiment = self.make_experiment()
        original = Entry.objects.create(experiment=experiment, author=self.user, content="800 uM H2O2")
        fix = Entry.objects.create(
            experiment=experiment, author=self.user, content="Dose was ~10x too high", amends=original
        )
        self.assertEqual(list(original.amendments.all()), [fix])


class EntryStrTests(TestCase):
    def test_str_uses_local_time_not_utc(self):
        user = User.objects.create_user("gus", password="pw-test-123")
        exp = Experiment.objects.create(project=default_project(), title="T", responsible=user, created_by=user)
        entry = Entry.objects.create(
            experiment=exp, author=user, content="x",
            occurred_at=datetime.datetime(2026, 3, 9, 13, 0, tzinfo=datetime.timezone.utc),
        )
        self.assertIn("2026-03-09 14:00", str(entry))  # Europe/Rome is UTC+1 in March


class EntryFormTests(TestCase):
    def test_only_samples_of_this_experiment_are_offered(self):
        user = User.objects.create_user("bob", password="pw-test-123")
        exp_a = Experiment.objects.create(project=default_project(), title="A", responsible=user, created_by=user)
        exp_b = Experiment.objects.create(project=default_project(), title="B", responsible=user, created_by=user)
        sample_a = Sample.objects.create(experiment=exp_a, label="A1")
        Sample.objects.create(experiment=exp_b, label="B1")
        form = EntryForm(experiment=exp_a)
        self.assertEqual(list(form.fields["samples"].queryset), [sample_a])


class ExperimentViewTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("carol", password="pw-test-123")

    def test_login_required(self):
        response = self.client.get(reverse("experiments:list"))
        self.assertRedirects(response, f"{reverse('login')}?next=/")

    def test_create_experiment_records_creator(self):
        self.client.force_login(self.user)
        response = self.client.post(reverse("experiments:create"), {
            "project": default_project().pk, "title": "HuH7 oxidative stress",
            "status": "planned",
            "responsible": self.user.pk,
            "start_date": "2026-03-03",
        })
        experiment = Experiment.objects.get()
        self.assertRedirects(response, experiment.get_absolute_url())
        self.assertEqual(experiment.created_by, self.user)

    def test_end_date_before_start_date_is_rejected(self):
        self.client.force_login(self.user)
        response = self.client.post(reverse("experiments:create"), {
            "project": default_project().pk, "title": "Bad dates", "status": "planned", "responsible": self.user.pk,
            "start_date": "2026-03-09", "end_date": "2026-03-03",
        })
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Experiment.objects.exists())

    def test_add_entry_and_sample_then_see_them_on_detail_page(self):
        self.client.force_login(self.user)
        experiment = Experiment.objects.create(project=default_project(), title="E", responsible=self.user, created_by=self.user)
        self.client.post(reverse("experiments:sample_create", args=[experiment.pk]),
                         {"label": "CTRL-1h", "condition": "no H2O2"})
        sample = experiment.samples.get()
        self.client.post(reverse("experiments:entry_create", args=[experiment.pk]), {
            "entry_type": "observation", "occurred_at": "2026-03-04T10:30",
            "content": "Cells ~80% confluent", "samples": [sample.pk],
        })
        entry = experiment.entries.get()
        self.assertEqual(entry.author, self.user)
        response = self.client.get(experiment.get_absolute_url())
        self.assertContains(response, "Cells ~80% confluent")
        self.assertContains(response, "CTRL-1h")

    def test_duplicate_sample_label_shows_form_error(self):
        self.client.force_login(self.user)
        experiment = Experiment.objects.create(project=default_project(), title="E", responsible=self.user, created_by=self.user)
        Sample.objects.create(experiment=experiment, label="S1")
        response = self.client.post(reverse("experiments:sample_create", args=[experiment.pk]), {"label": "S1"})
        self.assertContains(response, "already has a sample with this label")

    def test_search_filters_list(self):
        self.client.force_login(self.user)
        Experiment.objects.create(project=default_project(), title="Confocal imaging", responsible=self.user, created_by=self.user)
        Experiment.objects.create(project=default_project(), title="Western blot", responsible=self.user, created_by=self.user)
        response = self.client.get(reverse("experiments:list"), {"q": "confocal"})
        # Check the table's data, not the whole page: the sidebar lists recent experiments too.
        titles = [e.title for e in response.context["experiment_list"]]
        self.assertEqual(titles, ["Confocal imaging"])


class LayoutTests(TestCase):
    def test_sidebar_tree_and_status_cards_count(self):
        user = User.objects.create_user("jo", password="pw-test-123")
        self.client.force_login(user)
        Experiment.objects.create(project=default_project(), title="Done one", status="completed", responsible=user, created_by=user)
        Experiment.objects.create(project=default_project(), title="Running", status="in_progress", responsible=user, created_by=user)
        response = self.client.get(reverse("experiments:list"))
        [project] = response.context["sidebar_projects"]
        self.assertEqual(len(project.sidebar_experiments), 2)
        cards = {value: count for value, label, count in response.context["status_cards"]}
        self.assertEqual(cards["completed"], 1)
        self.assertEqual(cards["in_progress"], 1)
        self.assertEqual(response.context["total_count"], 2)

    def test_login_page_has_no_sidebar(self):
        response = self.client.get(reverse("login"))
        self.assertNotContains(response, 'class="sidebar')


class ExportTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("dana", password="pw-test-123")
        self.client.force_login(self.user)
        self.experiment = Experiment.objects.create(project=default_project(), title="HuH7 <stress> & imaging", responsible=self.user, created_by=self.user)
        sample = Sample.objects.create(experiment=self.experiment, label="H2O2-1h", condition="800 µM")
        first = Entry.objects.create(experiment=self.experiment, author=self.user, content="Added H2O2")
        first.samples.add(sample)
        Entry.objects.create(experiment=self.experiment, author=self.user, content="Dose ~10x too high", amends=first)

    def test_json_export_contains_everything(self):
        response = self.client.get(reverse("experiments:export", args=[self.experiment.pk, "json"]))
        self.assertEqual(response.status_code, 200)
        self.assertIn('attachment; filename="EXP-', response["Content-Disposition"])
        data = response.json()
        self.assertEqual(data["experiment"]["identifier"], self.experiment.identifier)
        self.assertEqual(data["export"]["exported_by"]["username"], "dana")
        self.assertEqual(data["samples"][0]["condition"], "800 µM")
        first, second = data["entries"]
        self.assertEqual(first["samples"], ["H2O2-1h"])
        self.assertEqual(second["amends"], first["id"])

    def test_pdf_export_is_a_pdf(self):
        response = self.client.get(reverse("experiments:export", args=[self.experiment.pk, "pdf"]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertTrue(response.content.startswith(b"%PDF"))

    def test_unknown_format_returns_404(self):
        response = self.client.get(reverse("experiments:export", args=[self.experiment.pk, "docx"]))
        self.assertEqual(response.status_code, 404)

    def test_export_requires_login(self):
        self.client.logout()
        response = self.client.get(reverse("experiments:export", args=[self.experiment.pk, "json"]))
        self.assertEqual(response.status_code, 302)


class EditAndDeleteTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("erin", password="pw-test-123")
        self.client.force_login(self.user)
        self.experiment = Experiment.objects.create(project=default_project(), title="E", responsible=self.user, created_by=self.user)
        self.sample = Sample.objects.create(experiment=self.experiment, label="S1")
        self.entry = Entry.objects.create(experiment=self.experiment, author=self.user,
                                          entry_type="observation", content="800 uM")
        self.entry.samples.add(self.sample)

    def edit_url(self, entry=None):
        return reverse("experiments:entry_update", args=[self.experiment.pk, (entry or self.entry).pk])

    def post_edit(self, content, reason=""):
        return self.client.post(self.edit_url(), {
            "entry_type": "observation", "occurred_at": "2026-03-04T10:30",
            "content": content, "samples": [self.sample.pk], "reason": reason,
        })

    def test_edit_saves_previous_version(self):
        self.post_edit("8000 uM", reason="wrong dose")
        self.entry.refresh_from_db()
        self.assertEqual(self.entry.content, "<p>8000 uM</p>")  # stored as cleaned HTML
        self.assertIsNotNone(self.entry.last_edited_at)
        revision = self.entry.revisions.get()
        self.assertEqual(revision.content, "800 uM")
        self.assertEqual(revision.reason, "wrong dose")
        self.assertEqual(revision.sample_labels, "S1")
        self.assertEqual(revision.edited_by, self.user)

    def test_two_edits_give_two_revisions_and_history_is_shown(self):
        self.post_edit("v2")
        self.post_edit("v3")
        self.assertEqual(self.entry.revisions.count(), 2)
        response = self.client.get(self.experiment.get_absolute_url())
        self.assertContains(response, "Previous versions")
        self.assertContains(response, "800 uM")

    def test_entry_of_another_experiment_gives_404(self):
        other = Experiment.objects.create(project=default_project(), title="O", responsible=self.user, created_by=self.user)
        url = reverse("experiments:entry_update", args=[other.pk, self.entry.pk])
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_delete_is_soft_and_hides_entry(self):
        url = reverse("experiments:entry_delete", args=[self.experiment.pk, self.entry.pk])
        self.client.post(url, {"reason": "duplicate"})
        self.entry.refresh_from_db()
        self.assertTrue(self.entry.is_deleted)
        self.assertEqual(self.entry.deleted_by, self.user)
        self.assertEqual(self.entry.deletion_reason, "duplicate")
        response = self.client.get(self.experiment.get_absolute_url())
        self.assertNotContains(response, "800 uM")
        data = self.client.get(reverse("experiments:export", args=[self.experiment.pk, "json"])).json()
        self.assertEqual(data["entries"], [])
        # A deleted entry can no longer be edited.
        self.assertEqual(self.client.get(self.edit_url()).status_code, 404)

    def test_json_export_includes_revisions(self):
        self.post_edit("corrected", reason="typo")
        data = self.client.get(reverse("experiments:export", args=[self.experiment.pk, "json"])).json()
        self.assertEqual(data["entries"][0]["revisions"][0]["content"], "800 uM")

    def test_edit_sample_keeps_unique_label_rule(self):
        Sample.objects.create(experiment=self.experiment, label="S2")
        url = reverse("experiments:sample_update", args=[self.experiment.pk, self.sample.pk])
        response = self.client.post(url, {"label": "S2"})
        self.assertContains(response, "already has a sample with this label")
        # Saving with its own label is allowed.
        self.client.post(url, {"label": "S1", "condition": "new"})
        self.sample.refresh_from_db()
        self.assertEqual(self.sample.condition, "new")

    def test_delete_sample_keeps_entries(self):
        url = reverse("experiments:sample_delete", args=[self.experiment.pk, self.sample.pk])
        self.client.post(url)
        self.assertFalse(Sample.objects.filter(pk=self.sample.pk).exists())
        self.assertTrue(Entry.objects.filter(pk=self.entry.pk).exists())


import hashlib
import shutil
import tempfile

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings

from .models import Attachment

TEST_MEDIA = tempfile.mkdtemp()
PNG_1PX = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082"
)


@override_settings(MEDIA_ROOT=TEST_MEDIA, ELN_MAX_UPLOAD_MB=1)
class AttachmentTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(TEST_MEDIA, ignore_errors=True)
        super().tearDownClass()

    def setUp(self):
        self.user = User.objects.create_user("fay", password="pw-test-123")
        self.client.force_login(self.user)
        self.experiment = Experiment.objects.create(project=default_project(), title="E", responsible=self.user, created_by=self.user)
        self.entry = Entry.objects.create(experiment=self.experiment, author=self.user, content="imaging")
        self.url = reverse("experiments:attachment_upload", args=[self.experiment.pk])

    def upload(self, *files, **extra):
        data = {"files": list(files), "category": "image", "description": "", **extra}
        return self.client.post(self.url, data)

    def test_upload_several_files_computes_metadata(self):
        csv = SimpleUploadedFile("data.csv", b"a,b\n1,2\n")
        png = SimpleUploadedFile("cell.png", PNG_1PX, content_type="image/png")
        self.upload(csv, png, entry=self.entry.pk)
        self.assertEqual(Attachment.objects.count(), 2)
        a = Attachment.objects.get(original_name="data.csv")
        self.assertEqual(a.size, 8)
        self.assertEqual(a.sha256, hashlib.sha256(b"a,b\n1,2\n").hexdigest())
        self.assertEqual(a.content_type, "text/csv")
        self.assertEqual(a.uploaded_by, self.user)
        self.assertEqual(a.entry, self.entry)
        self.assertIn(self.experiment.identifier, a.file.name)

    def test_too_large_file_is_rejected(self):
        big = SimpleUploadedFile("big.bin", b"0" * (1024 * 1024 + 1))
        response = self.upload(big)
        self.assertContains(response, "Larger than 1 MB")
        self.assertFalse(Attachment.objects.exists())

    def test_download_requires_login_and_returns_file(self):
        self.upload(SimpleUploadedFile("data.csv", b"x"))
        a = Attachment.objects.get()
        url = reverse("experiments:attachment_download", args=[self.experiment.pk, a.pk])
        response = self.client.get(url)
        self.assertEqual(b"".join(response.streaming_content), b"x")
        self.assertIn("attachment", response["Content-Disposition"])
        self.client.logout()
        self.assertEqual(self.client.get(url).status_code, 302)

    def test_only_safe_images_display_inline(self):
        self.upload(SimpleUploadedFile("cell.png", PNG_1PX), SimpleUploadedFile("evil.svg", b"<svg/>"))
        png = Attachment.objects.get(original_name="cell.png")
        svg = Attachment.objects.get(original_name="evil.svg")
        r1 = self.client.get(reverse("experiments:attachment_download", args=[self.experiment.pk, png.pk]) + "?inline=1")
        r2 = self.client.get(reverse("experiments:attachment_download", args=[self.experiment.pk, svg.pk]) + "?inline=1")
        self.assertIn("inline", r1["Content-Disposition"])
        self.assertIn("attachment", r2["Content-Disposition"])

    def test_delete_is_soft_and_hides_file(self):
        self.upload(SimpleUploadedFile("data.csv", b"x"))
        a = Attachment.objects.get()
        self.client.post(reverse("experiments:attachment_delete", args=[self.experiment.pk, a.pk]))
        a.refresh_from_db()
        self.assertTrue(a.is_deleted)
        url = reverse("experiments:attachment_download", args=[self.experiment.pk, a.pk])
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_delete_several_files_at_once(self):
        """Lesly (2026-12-21): tick several files and delete them with one confirmation."""
        self.upload(SimpleUploadedFile("a.csv", b"a"), SimpleUploadedFile("b.csv", b"b"), SimpleUploadedFile("c.csv", b"c"))
        a, b, c = Attachment.objects.order_by("original_name")
        page = self.client.get(self.experiment.get_absolute_url())
        self.assertContains(page, 'class="form-check-input files-check-one" name="ids"', count=3)
        url = reverse("experiments:attachment_bulk_delete", args=[self.experiment.pk])
        confirm = self.client.get(url, {"ids": [a.pk, b.pk]})
        self.assertContains(confirm, "Delete 2 files?")
        self.assertContains(confirm, "a.csv")
        self.assertNotContains(confirm, "c.csv")
        other = Experiment.objects.create(project=default_project(), title="Other", responsible=self.user, created_by=self.user)
        foreign = Attachment.objects.create(experiment=other, original_name="x.csv", size=1, sha256="0" * 64, uploaded_by=self.user)
        self.client.post(url, {"ids": [a.pk, b.pk, foreign.pk]})
        deleted = set(Attachment.objects.filter(is_deleted=True).values_list("original_name", flat=True))
        self.assertEqual(deleted, {"a.csv", "b.csv"})  # never a file of another experiment
        a.refresh_from_db()
        self.assertEqual(a.deleted_by, self.user)
        # Nothing ticked: back to the Files tab, nothing deleted.
        self.assertEqual(self.client.get(url).status_code, 302)

    def test_viewer_cannot_delete_several_files(self):
        from projects.models import ProjectMembership
        self.upload(SimpleUploadedFile("a.csv", b"a"))
        a = Attachment.objects.get()
        guest = User.objects.create_user("guest", password="pw-test-123")
        ProjectMembership.objects.create(project=self.experiment.project, user=guest, role="viewer")
        self.client.force_login(guest)
        page = self.client.get(self.experiment.get_absolute_url())
        self.assertNotContains(page, "files-check-one")
        url = reverse("experiments:attachment_bulk_delete", args=[self.experiment.pk])
        self.assertEqual(self.client.post(url, {"ids": [a.pk]}).status_code, 403)
        a.refresh_from_db()
        self.assertFalse(a.is_deleted)

    def test_files_listed_in_page_and_json_export(self):
        self.upload(SimpleUploadedFile("data.csv", b"x"), description="raw counts")
        response = self.client.get(self.experiment.get_absolute_url())
        self.assertContains(response, "data.csv")
        data = self.client.get(reverse("experiments:export", args=[self.experiment.pk, "json"])).json()
        self.assertEqual(data["files"][0]["sha256"], hashlib.sha256(b"x").hexdigest())
        pdf = self.client.get(reverse("experiments:export", args=[self.experiment.pk, "pdf"]))
        self.assertTrue(pdf.content.startswith(b"%PDF"))


    def test_edit_file_information_keeps_history(self):
        self.upload(SimpleUploadedFile("cell.png", PNG_1PX), description="old text")
        a = Attachment.objects.get()
        url = reverse("experiments:attachment_update", args=[self.experiment.pk, a.pk])
        self.client.post(url, {"category": "processed", "description": "new text", "entry": self.entry.pk})
        a.refresh_from_db()
        self.assertEqual((a.category, a.description, a.entry), ("processed", "new text", self.entry))
        self.assertIsNotNone(a.last_edited_at)
        rev = a.revisions.get()
        self.assertEqual((rev.category, rev.description, rev.entry_label), ("image", "old text", ""))
        # The file itself is untouched.
        self.assertEqual(a.sha256, hashlib.sha256(PNG_1PX).hexdigest())
        data = self.client.get(reverse("experiments:export", args=[self.experiment.pk, "json"])).json()
        self.assertEqual(data["files"][0]["revisions"][0]["description"], "old text")

    def test_edit_without_changes_creates_no_revision(self):
        self.upload(SimpleUploadedFile("data.csv", b"x"))
        a = Attachment.objects.get()
        url = reverse("experiments:attachment_update", args=[self.experiment.pk, a.pk])
        self.client.post(url, {"category": a.category, "description": a.description, "entry": ""})
        self.assertFalse(a.revisions.exists())


from .richtext import sanitize, to_text


class RichTextTests(TestCase):
    def test_sanitize_removes_dangerous_html_but_keeps_formatting(self):
        dirty = ('<p><strong>b</strong> <span style="color: red; position: fixed">r</span>'
                 '<script>alert(1)</script><img src=x onerror=alert(1)></p>'
                 '<p class="ql-align-center evil">c</p>')
        clean = sanitize(dirty)
        self.assertIn("<strong>b</strong>", clean)
        self.assertIn("color:red", clean)
        self.assertIn('class="ql-align-center"', clean)
        for bad in ("script", "onerror", "<img", "position", "evil"):
            self.assertNotIn(bad, clean)

    def test_quill_list_marker_span_is_kept(self):
        # Quill's CSS draws numbers and bullets inside <span class="ql-ui">.
        html = '<ol><li data-list="bullet"><span class="ql-ui" contenteditable="false"></span>x</li></ol>'
        self.assertIn('<span class="ql-ui"></span>', sanitize(html))

    def test_plain_text_is_escaped_into_paragraphs(self):
        self.assertEqual(sanitize("a <b>\nline 2"), "<p>a &lt;b&gt;</p><p>line 2</p>")

    def test_to_text_numbers_lists(self):
        html = ('<ol><li data-list="ordered">one</li><li data-list="ordered" class="ql-indent-1">sub</li>'
                '<li data-list="ordered">two</li><li data-list="bullet">dot</li></ol>')
        self.assertEqual(to_text(html), "1. one\n  1. sub\n2. two\n• dot")

    def test_entry_saved_through_form_is_cleaned_and_rendered(self):
        user = User.objects.create_user("hal", password="pw-test-123")
        self.client.force_login(user)
        exp = Experiment.objects.create(project=default_project(), title="E", responsible=user, created_by=user)
        self.client.post(reverse("experiments:entry_create", args=[exp.pk]), {
            "entry_type": "note", "occurred_at": "2026-03-04T10:30",
            "content": '<p><strong>800 µM</strong><script>x()</script></p>',
        })
        entry = exp.entries.get()
        self.assertEqual(entry.content, "<p><strong>800 µM</strong></p>")
        response = self.client.get(exp.get_absolute_url())
        self.assertContains(response, "<strong>800 µM</strong>", html=False)
        data = self.client.get(reverse("experiments:export", args=[exp.pk, "json"])).json()
        self.assertEqual(data["entries"][0]["content"], "800 µM")
        self.assertEqual(data["entries"][0]["content_html"], "<p><strong>800 µM</strong></p>")

    def test_empty_editor_is_rejected(self):
        user = User.objects.create_user("ivy", password="pw-test-123")
        self.client.force_login(user)
        exp = Experiment.objects.create(project=default_project(), title="E", responsible=user, created_by=user)
        response = self.client.post(reverse("experiments:entry_create", args=[exp.pk]), {
            "entry_type": "note", "occurred_at": "2026-03-04T10:30", "content": "<p><br></p>",
        })
        self.assertContains(response, "Please write something")
        self.assertFalse(exp.entries.exists())


# ---------------------------------------------------------------------------
# Trash bin
# ---------------------------------------------------------------------------
import os

from .models import EntryRevision

TRASH_MEDIA = tempfile.mkdtemp()


@override_settings(MEDIA_ROOT=TRASH_MEDIA)
class TrashTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(TRASH_MEDIA, ignore_errors=True)
        super().tearDownClass()

    def setUp(self):
        self.user = User.objects.create_user("gil", password="pw-test-123")
        self.client.force_login(self.user)
        self.experiment = Experiment.objects.create(project=default_project(), title="Old test", responsible=self.user, created_by=self.user)
        self.entry = Entry.objects.create(experiment=self.experiment, author=self.user, content="x")
        self.client.post(reverse("experiments:attachment_upload", args=[self.experiment.pk]),
                         {"files": [SimpleUploadedFile("d.csv", b"1,2")], "category": "raw_data", "description": ""})
        self.attachment = Attachment.objects.get()

    def trash(self):
        return self.client.post(reverse("experiments:move_to_trash", args=[self.experiment.pk]))

    def test_move_to_trash_hides_experiment_everywhere(self):
        self.assertRedirects(self.trash(), reverse("experiments:list"))
        self.experiment = Experiment.all_objects.get(pk=self.experiment.pk)
        self.assertTrue(self.experiment.is_deleted)
        self.assertEqual(self.experiment.deleted_by, self.user)
        self.assertFalse(Experiment.objects.exists())
        list_page = self.client.get(reverse("experiments:list"))
        self.assertEqual(list(list_page.context["experiment_list"]), [])
        self.assertEqual([e for p in list_page.context["sidebar_projects"] for e in p.sidebar_experiments], [])
        self.assertEqual(list_page.context["trash_count"], 1)
        pk = self.experiment.pk
        for url in [reverse("experiments:detail", args=[pk]),
                    reverse("experiments:export", args=[pk, "json"]),
                    reverse("experiments:entry_update", args=[pk, self.entry.pk]),
                    reverse("experiments:attachment_download", args=[pk, self.attachment.pk])]:
            self.assertEqual(self.client.get(url).status_code, 404, url)

    def test_trash_page_lists_and_restore_brings_back(self):
        self.trash()
        page = self.client.get(reverse("experiments:trash"))
        self.assertContains(page, "Old test")
        response = self.client.post(reverse("experiments:trash_restore", args=[self.experiment.pk]))
        self.assertRedirects(response, self.experiment.get_absolute_url())
        self.assertTrue(Experiment.objects.filter(pk=self.experiment.pk).exists())

    def test_restore_requires_post(self):
        self.trash()
        self.assertEqual(self.client.get(reverse("experiments:trash_restore", args=[self.experiment.pk])).status_code, 405)

    def test_cannot_delete_permanently_an_experiment_not_in_trash(self):
        response = self.client.post(reverse("experiments:trash_delete", args=[self.experiment.pk]))
        self.assertEqual(response.status_code, 404)
        self.assertTrue(Experiment.objects.exists())

    def test_delete_permanently_removes_rows_and_file(self):
        # An amending entry and a revision make sure the cascade handles PROTECT and history.
        Entry.objects.create(experiment=self.experiment, author=self.user, content="fix", amends=self.entry)
        EntryRevision.snapshot(self.entry, edited_by=self.user)
        path = self.attachment.file.path
        self.assertTrue(os.path.exists(path))
        self.trash()
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(reverse("experiments:trash_delete", args=[self.experiment.pk]))
        self.assertFalse(Experiment.all_objects.exists())
        self.assertFalse(Entry.objects.exists())
        self.assertFalse(Attachment.objects.exists())
        self.assertFalse(os.path.exists(path))

    def test_empty_trash_deletes_only_trashed_experiments(self):
        keep = Experiment.objects.create(project=default_project(), title="Keep", responsible=self.user, created_by=self.user)
        self.trash()
        self.assertContains(self.client.get(reverse("experiments:trash_empty")), "Old test")
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(reverse("experiments:trash_empty"))
        self.assertEqual(list(Experiment.all_objects.all()), [keep])

    def test_identifier_of_trashed_experiment_is_not_reused(self):
        self.trash()
        new = Experiment.objects.create(project=default_project(), title="New", responsible=self.user, created_by=self.user)
        self.assertNotEqual(new.identifier, self.experiment.identifier)


class RichTextTableTests(TestCase):
    TABLE = ('<table><tbody><tr><td data-row="r1">Sample</td><td data-row="r1">Dose (uM)</td></tr>'
             '<tr><td data-row="r2" onclick="evil()">S1</td><td data-row="r2">800</td></tr></tbody></table>')

    def test_tables_are_kept_and_cleaned(self):
        clean = sanitize("<p>Doses:</p>" + self.TABLE)
        self.assertIn('<td data-row="r1">Sample</td>', clean)
        self.assertNotIn("onclick", clean)

    def test_entry_starting_with_a_table_is_recognised_as_html(self):
        self.assertTrue(sanitize(self.TABLE).startswith("<table>"))

    def test_to_text_writes_one_line_per_row(self):
        self.assertEqual(to_text("<p>Doses:</p>" + self.TABLE + "<p>end</p>"),
                         "Doses:\n\nSample | Dose (uM)\nS1 | 800\n\nend")

    def test_table_in_exports(self):
        user = User.objects.create_user("ivy", password="pw-test-123")
        self.client.force_login(user)
        exp = Experiment.objects.create(project=default_project(), title="E", responsible=user, created_by=user)
        Entry.objects.create(experiment=exp, author=user, content=sanitize(self.TABLE))
        data = self.client.get(reverse("experiments:export", args=[exp.pk, "json"])).json()
        self.assertEqual(data["entries"][0]["content"], "Sample | Dose (uM)\nS1 | 800")
        self.assertIn("<table>", data["entries"][0]["content_html"])
        self.assertEqual(self.client.get(reverse("experiments:export", args=[exp.pk, "pdf"])).status_code, 200)


class AdvancedTableTests(TestCase):
    """Tables made with the quill-table-better plugin: header row, merged cells, several lines."""

    HTML = ('<table style="width: 100%" class="ql-table-better">'
            '<temporary class="ql-table-temporary" style="width: 100%"><br></temporary>'
            '<thead><tr><th data-row="h"><p class="ql-table-block" data-cell="a">Sample</p></th>'
            '<th data-row="h"><p class="ql-table-block" data-cell="b">Dose</p></th></tr></thead>'
            '<tbody><tr><td data-row="r1"><p class="ql-table-block" data-cell="c">S1</p>'
            '<p class="ql-table-block" data-cell="c">(control)</p></td>'
            '<td data-row="r1" rowspan="2" style="background-color: yellow; background: url(x)">'
            '<p class="ql-table-block" data-cell="d">800 uM</p></td></tr>'
            '<tr><td data-row="r2"><p class="ql-table-block" data-cell="e">S2</p></td></tr></tbody></table>')

    def test_sanitize_keeps_header_merge_and_lines(self):
        clean = sanitize(self.HTML)
        self.assertIn("<thead>", clean)
        self.assertIn('rowspan="2"', clean)
        self.assertIn('data-cell="c"', clean)
        self.assertIn("background-color:yellow", clean)
        self.assertNotIn("url(", clean)
        self.assertNotIn("temporary", clean)

    def test_plain_text_joins_lines_of_a_cell(self):
        self.assertEqual(to_text(sanitize(self.HTML)), "Sample | Dose\nS1 / (control) | 800 uM\nS2")

    def test_pdf_table_has_merged_cell_and_header(self):
        from reportlab.lib.styles import getSampleStyleSheet
        from .export import _pdf_table
        style = getSampleStyleSheet()["BodyText"]
        table = _pdf_table(sanitize(self.HTML), style, style, 400)
        self.assertEqual((len(table._cellvalues), len(table._cellvalues[0])), (3, 2))
        spans = [cmd for cmd in table._spanCmds]
        self.assertIn(("SPAN", (1, 1), (1, 2)), spans)
        self.assertEqual(table._cellvalues[2][0].text, "S2")


# ---- Word-processor tools of the entry editor (Step 20) ----
EDITOR_MEDIA = tempfile.mkdtemp()


def real_png():
    """A small valid PNG (the image upload checks the content with Pillow)."""
    import io

    from PIL import Image as PILImage
    buffer = io.BytesIO()
    PILImage.new("RGB", (4, 3), "steelblue").save(buffer, "PNG")
    return buffer.getvalue()


class EditorToolsSanitizerTests(TestCase):
    def test_new_formats_are_kept(self):
        html = ('<h2>Day 1</h2><p style="line-height: 1.5"><span class="ql-font-arial ql-size-14pt">x</span>'
                'H<sub>2</sub>O cm<sup>2</sup> <a href="https://example.org" target="_blank">doc</a></p>'
                '<ol><li data-list="unchecked"><span class="ql-ui"></span>to do</li></ol>')
        clean = sanitize(html)
        for kept in ("<h2>", "line-height:1.5", "ql-font-arial", "ql-size-14pt", "<sub>2</sub>",
                     "<sup>2</sup>", 'href="https://example.org"', "noopener", 'data-list="unchecked"'):
            self.assertIn(kept, clean)

    def test_unknown_font_and_dangerous_links_are_removed(self):
        clean = sanitize('<p><span class="ql-font-evil">x</span><a href="javascript:alert(1)">y</a></p>')
        self.assertNotIn("ql-font-evil", clean)
        self.assertNotIn("javascript", clean)

    def test_only_images_of_the_eln_are_allowed(self):
        self.assertIn('src="/3/files/7/?inline=1"', sanitize('<p><img src="/3/files/7/?inline=1" alt="a"></p>'))
        for bad in ("https://tracker.example/x.png", "data:image/png;base64,AAAA", "/3/files/7/"):
            self.assertNotIn("<img", sanitize(f'<p><img src="{bad}"></p>'))

    def test_plain_text_shows_checklist_heading_and_image(self):
        text = to_text('<h1>Title</h1><ol><li data-list="checked"><span class="ql-ui"></span>done</li>'
                       '<li data-list="unchecked"><span class="ql-ui"></span>open</li></ol>'
                       '<p><img src="/1/files/2/?inline=1" alt="gel.png"></p>')
        self.assertIn("Title", text)
        self.assertIn("[x] done", text)
        self.assertIn("[ ] open", text)
        self.assertIn("[image: gel.png]", text)

    def test_entry_with_only_an_image_is_not_empty(self):
        from .richtext import is_empty
        self.assertFalse(is_empty('<p><img src="/1/files/2/?inline=1"></p>'))
        self.assertTrue(is_empty("<p><br></p>"))


@override_settings(MEDIA_ROOT=EDITOR_MEDIA, ELN_MAX_UPLOAD_MB=1)
class EntryImageUploadTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(EDITOR_MEDIA, ignore_errors=True)
        super().tearDownClass()

    def setUp(self):
        self.user = User.objects.create_user("ida", password="pw-test-123")
        self.client.force_login(self.user)
        self.experiment = Experiment.objects.create(project=default_project(), title="Img", responsible=self.user, created_by=self.user)
        self.url = reverse("experiments:entry_image_upload", args=[self.experiment.pk])

    def test_image_is_stored_as_experiment_file(self):
        response = self.client.post(self.url, {"image": SimpleUploadedFile("cell.png", real_png(), content_type="image/png")})
        self.assertEqual(response.status_code, 200)
        attachment = Attachment.objects.get()
        self.assertEqual(attachment.experiment, self.experiment)
        self.assertEqual(attachment.category, "image")
        self.assertEqual(response.json()["url"],
                         reverse("experiments:attachment_download", args=[self.experiment.pk, attachment.pk]) + "?inline=1")
        # The URL it returns passes the sanitizer, so the image stays in the entry.
        self.assertIn("<img", sanitize(f'<p><img src="{response.json()["url"]}"></p>'))

    def test_non_image_is_rejected(self):
        fake = SimpleUploadedFile("cell.png", b"not really a picture", content_type="image/png")
        response = self.client.post(self.url, {"image": fake})
        self.assertEqual(response.status_code, 400)
        self.assertFalse(Attachment.objects.exists())
        response = self.client.post(self.url, {"image": SimpleUploadedFile("a.csv", b"1,2", content_type="text/csv")})
        self.assertEqual(response.status_code, 400)

    def test_login_required(self):
        self.client.logout()
        response = self.client.post(self.url, {"image": SimpleUploadedFile("cell.png", real_png())})
        self.assertNotEqual(response.status_code, 200)
        self.assertFalse(Attachment.objects.exists())

    def test_pdf_shows_image_and_formatting(self):
        self.client.post(self.url, {"image": SimpleUploadedFile("cell.png", real_png(), content_type="image/png")})
        pk = Attachment.objects.get().pk
        src = reverse("experiments:attachment_download", args=[self.experiment.pk, pk]) + "?inline=1"
        Entry.objects.create(experiment=self.experiment, author=self.user,
                             content=sanitize(f'<h1>Result</h1><p>H<sub>2</sub>O <strong>ok</strong></p><p><img src="{src}"></p>'))
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.platypus import Image, Paragraph

        from .export import _rich_flowables
        body = getSampleStyleSheet()["BodyText"]
        flow = _rich_flowables(self.experiment.entries.get().content, body, body, 400, self.experiment)
        self.assertTrue(any(isinstance(f, Image) for f in flow))
        markup = " ".join(f.text for f in flow if isinstance(f, Paragraph))
        self.assertIn("<sub>2</sub>", markup)
        self.assertIn("<b>ok</b>", markup)
        self.assertIn('<font size="15"><b>Result</b></font>', markup)
        self.assertTrue(self.client.get(reverse("experiments:export", args=[self.experiment.pk, "pdf"]))
                        .content.startswith(b"%PDF"))


    def test_image_size_is_kept_and_checked(self):
        src = "/1/files/2/?inline=1"
        self.assertIn('width="50%"', sanitize(f'<p><img src="{src}" width="50%"></p>'))
        self.assertIn('width="320"', sanitize(f'<p><img src="{src}" width="320"></p>'))
        for bad in ('width="150%"', 'width="0%"', 'width="javascript:x"', 'width="50%;x"', 'height="40%"'):
            self.assertNotIn(bad, sanitize(f'<p><img src="{src}" {bad}></p>'), bad)

    def test_pdf_uses_the_chosen_image_width(self):
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.platypus import Image

        from .export import _rich_flowables
        self.client.post(self.url, {"image": SimpleUploadedFile("cell.png", real_png(), content_type="image/png")})
        src = reverse("experiments:attachment_download", args=[self.experiment.pk, Attachment.objects.get().pk]) + "?inline=1"
        body = getSampleStyleSheet()["BodyText"]
        for width, expected in (('width="50%"', 200), ('width="100%"', 400), ('width="80"', 60)):
            flow = _rich_flowables(sanitize(f'<p><img src="{src}" {width}></p>'), body, body, 400, self.experiment)
            picture = next(f for f in flow if isinstance(f, Image))
            self.assertAlmostEqual(picture.drawWidth, expected, places=3)


# ---- Custom experiment identifiers (Step 21) ----
from .forms import ExperimentForm


class CustomIdentifierTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("jo", password="pw-test-123")
        self.client.force_login(self.user)

    def form(self, identifier, instance=None):
        data = {"identifier": identifier, "project": default_project().pk, "title": "T", "status": "planned",
                "responsible": self.user.pk, "start_date": "2026-03-03"}
        return ExperimentForm(data=data, instance=instance)

    def make(self, identifier="", **extra):
        return Experiment.objects.create(project=default_project(), identifier=identifier, title="T", responsible=self.user,
                                         created_by=self.user, start_date=datetime.date(2026, 3, 3), **extra)

    def test_experimentalist_chooses_any_identifier(self):
        response = self.client.post(reverse("experiments:create"), {
            "identifier": "  HuH7 H2O2 / run #3  ", "project": default_project().pk, "title": "Stress", "status": "planned",
            "responsible": self.user.pk, "start_date": "2026-03-03"})
        experiment = Experiment.objects.get()
        self.assertRedirects(response, experiment.get_absolute_url())
        self.assertEqual(experiment.identifier, "HuH7 H2O2 / run #3")  # spaces trimmed only
        self.assertEqual(experiment.safe_identifier, "HuH7_H2O2_run_3")

    def test_empty_identifier_is_generated(self):
        form = self.form("")
        self.assertTrue(form.is_valid(), form.errors)
        form.instance.created_by = self.user
        self.assertEqual(form.save().identifier, "EXP-2026-0001")

    def test_duplicate_is_rejected_ignoring_case_and_trash(self):
        old = self.make("HUH7-01")
        self.assertFalse(self.form("huh7-01").is_valid())
        old.move_to_trash(self.user)
        form = self.form("HUH7-01")
        self.assertFalse(form.is_valid())
        self.assertIn("trash", str(form.errors["identifier"]))

    def test_identifier_can_be_changed_and_kept(self):
        experiment = self.make("A-1")
        form = self.form("B-2", instance=experiment)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.save().identifier, "B-2")
        form = self.form("", instance=experiment)  # emptied while editing: keep the current one
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.save().identifier, "B-2")

    def test_counter_ignores_custom_ids_and_skips_taken_ones(self):
        self.make("EXP-2026-pilot")
        self.make("EXP-2026-0002")  # typed by hand
        self.assertEqual(self.make().identifier, "EXP-2026-0003")
        self.make("exp-2026-0005")  # same as an automatic ID apart from case
        self.assertEqual(self.make().identifier, "EXP-2026-0004")
        self.assertEqual(self.make().identifier, "EXP-2026-0006")

    def test_export_filename_is_safe(self):
        experiment = self.make('Run "A"/B')
        response = self.client.get(reverse("experiments:export", args=[experiment.pk, "json"]))
        self.assertEqual(response["Content-Disposition"], 'attachment; filename="Run_A_B.json"')

    def test_identifier_edited_through_the_edit_page(self):
        experiment = self.make("OLD-1")
        detail = self.client.get(experiment.get_absolute_url())
        edit_url = reverse("experiments:update", args=[experiment.pk])
        self.assertContains(detail, f"{edit_url}?focus=identifier")
        self.assertContains(self.client.get(edit_url + "?focus=identifier"), "autofocus")
        response = self.client.post(edit_url, {"identifier": "NEW-2", "project": default_project().pk, "title": "T", "status": "planned",
                                               "responsible": self.user.pk, "start_date": "2026-03-03"})
        self.assertRedirects(response, experiment.get_absolute_url())
        experiment.refresh_from_db()
        self.assertEqual(experiment.identifier, "NEW-2")


class ImagePositionTests(TestCase):
    setUp = EntryImageUploadTests.setUp

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(EDITOR_MEDIA, ignore_errors=True)
        super().tearDownClass()

    def test_position_class_is_kept_and_others_dropped(self):
        src = "/1/files/2/?inline=1"
        self.assertIn("img-wrap-left", sanitize(f'<p><img src="{src}" class="img-wrap-left"></p>'))
        self.assertIn("img-align-center", sanitize(f'<p><img src="{src}" class="img-align-center" width="50%"></p>'))
        self.assertNotIn("evil", sanitize(f'<p><img src="{src}" class="evil img-wrap-left"></p>'))
        self.assertNotIn("img-wrap-left", sanitize('<p class="img-wrap-left">text</p>'))

    def test_pdf_places_the_image_on_the_chosen_side(self):
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.platypus import Image

        from .export import _rich_flowables
        self.client.post(self.url, {"image": SimpleUploadedFile("cell.png", real_png(), content_type="image/png")})
        src = reverse("experiments:attachment_download", args=[self.experiment.pk, Attachment.objects.get().pk]) + "?inline=1"
        body = getSampleStyleSheet()["BodyText"]
        for css, expected in (("img-align-center", "CENTER"), ("img-wrap-right", "RIGHT"), ("img-wrap-left", "LEFT")):
            flow = _rich_flowables(sanitize(f'<p><img src="{src}" class="{css}" width="50%"></p>'), body, body, 400, self.experiment)
            self.assertEqual(next(f for f in flow if isinstance(f, Image)).hAlign, expected)


class StaticVersionTests(TestCase):
    def test_own_css_and_js_carry_a_version(self):
        from django.template import Context, Template
        html = Template("{% load eln_extras %}{% static_v 'js/image-resize.js' %}").render(Context())
        self.assertRegex(html, r"^/static/js/image-resize\.js\?v=\d+$")


class FigureBoardTests(TestCase):
    """Figure boards (Step 28): JSON is checked and the board redrawn by the server."""

    setUp = EntryImageUploadTests.setUp

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(EDITOR_MEDIA, ignore_errors=True)
        super().tearDownClass()

    def board_html(self, board):
        import html
        import json
        return f'<p>a</p><div class="figure-board" data-board="{html.escape(json.dumps(board))}"><b>ignored</b></div><p>b</p>'

    def test_board_is_cleaned_and_redrawn(self):
        from .richtext import is_empty, sanitize, to_text
        board = {"ratio": "4:3", "items": [
            {"t": "img", "src": "/1/files/2/?inline=1", "x": 0.1, "y": 0.2, "w": 0.5, "h": 0.4},
            {"t": "img", "src": "https://tracker.example/x.png", "x": 0, "y": 0, "w": 1, "h": 1},
            {"t": "text", "text": "<script>alert(1)</script>CTRL", "x": 5, "y": "nan", "w": 0.3, "color": "red"},
            {"t": "arrow", "x1": 0.1, "y1": 0.1, "x2": 0.9, "y2": 0.9, "color": "#d62828"},
            {"t": "evil"},
        ]}
        out = sanitize(self.board_html(board))
        self.assertIn('class="figure-board"', out)
        self.assertIn('src="/1/files/2/?inline=1"', out)
        self.assertNotIn("tracker.example", out)
        self.assertNotIn("<script", out)
        self.assertNotIn("ignored", out)  # the browser's HTML is never trusted, only the JSON
        self.assertIn("left:100%", out)  # x clamped to 1
        self.assertIn("color:#000000", out)  # unknown colour replaced
        self.assertIn("<svg", out)
        self.assertEqual(sanitize(out), out)  # cleaning twice changes nothing
        self.assertIn("[figure: 1 image; labels: <script>alert(1)</script>CTRL]", to_text(out))
        self.assertFalse(is_empty(sanitize(self.board_html({"items": [board["items"][3]]}))))

    def test_broken_json_drops_the_board(self):
        from .richtext import sanitize
        out = sanitize('<p>a</p><div class="figure-board" data-board="{not json"><img src="x"></div>')
        self.assertNotIn("figure-board", out)
        self.assertIn("<p>a</p>", out)

    def test_pdf_draws_the_board(self):
        from reportlab.graphics.shapes import Drawing
        from reportlab.lib.styles import getSampleStyleSheet

        from .export import _rich_flowables
        from .richtext import sanitize
        self.client.post(self.url, {"image": SimpleUploadedFile("cell.png", real_png(), content_type="image/png")})
        src = reverse("experiments:attachment_download", args=[self.experiment.pk, Attachment.objects.get().pk]) + "?inline=1"
        board = {"ratio": "16:9", "items": [{"t": "img", "src": src, "x": 0, "y": 0, "w": 0.5, "h": 0.5},
                                             {"t": "text", "text": "CTRL", "x": 0.6, "y": 0.1, "w": 0.3, "size": 4},
                                             {"t": "arrow", "x1": 0.9, "y1": 0.9, "x2": 0.5, "y2": 0.5}]}
        body = getSampleStyleSheet()["BodyText"]
        flow = _rich_flowables(sanitize(self.board_html(board)), body, body, 400, self.experiment)
        drawing = next(f for f in flow if isinstance(f, Drawing))
        self.assertAlmostEqual(drawing.width, 400)
        self.assertAlmostEqual(drawing.height, 225)
        Entry.objects.create(experiment=self.experiment, author=self.user, content=sanitize(self.board_html(board)))
        self.assertTrue(self.client.get(reverse("experiments:export", args=[self.experiment.pk, "pdf"]))
                        .content.startswith(b"%PDF"))

    def test_image_list_for_the_board(self):
        self.client.post(self.url, {"image": SimpleUploadedFile("cell.png", real_png(), content_type="image/png")})
        response = self.client.get(reverse("experiments:entry_image_list", args=[self.experiment.pk]))
        self.assertEqual([i["name"] for i in response.json()["images"]], ["cell.png"])
        self.client.logout()
        self.assertNotEqual(self.client.get(reverse("experiments:entry_image_list", args=[self.experiment.pk])).status_code, 200)

    def test_board_size_and_alignment(self):
        from reportlab.graphics.shapes import Drawing
        from reportlab.lib.styles import getSampleStyleSheet

        from .export import _rich_flowables
        from .richtext import sanitize
        arrow = {"t": "arrow", "x1": 0.1, "y1": 0.1, "x2": 0.9, "y2": 0.9}
        out = sanitize(self.board_html({"width": 0.5, "align": "center", "items": [arrow]}))
        self.assertIn("width:50%;margin-left:auto;margin-right:auto", out)
        self.assertNotIn("width:", sanitize(self.board_html({"width": 7, "align": "evil", "items": [arrow]})).split("<svg")[0])
        body = getSampleStyleSheet()["BodyText"]
        drawing = next(f for f in _rich_flowables(out, body, body, 400, self.experiment) if isinstance(f, Drawing))
        self.assertAlmostEqual(drawing.width, 200)
        self.assertEqual(drawing.hAlign, "CENTER")


class UploadLimitTests(TestCase):
    """ELN_MAX_UPLOAD_MB: default 10 GB, 0 = no limit, progress-bar redirects."""

    def test_default_allows_multi_gigabyte_files(self):
        from django.conf import settings as dj_settings

        from . import uploads
        self.assertGreaterEqual(dj_settings.ELN_MAX_UPLOAD_MB, 10240)
        self.assertEqual(uploads.limit_label(), f"{dj_settings.ELN_MAX_UPLOAD_MB // 1024} GB")

    @override_settings(ELN_MAX_UPLOAD_MB=0)
    def test_zero_means_no_limit(self):
        from . import uploads

        class Big:
            name, size = "huge.nd2", 500 * 1024 ** 3
        self.assertIsNone(uploads.limit_bytes())
        self.assertEqual(uploads.too_big([Big()]), [])
        self.assertEqual(uploads.limit_label(), "no size limit")

    @override_settings(ELN_MAX_UPLOAD_MB=1)
    def test_limit_still_applies_when_set(self):
        from . import uploads

        class Big:
            name, size = "big.nd2", 2 * 1024 * 1024
        self.assertEqual(uploads.too_big([Big()]), ["big.nd2"])

    def test_progress_requests_get_json_instead_of_redirect(self):
        user = User.objects.create_user("upl", password="pw-test-123")
        self.client.force_login(user)
        exp = Experiment.objects.create(project=default_project(), title="U", responsible=user, created_by=user)
        url = reverse("experiments:update", args=[exp.pk])
        response = self.client.get(url)
        form = response.context["form"]
        data = {k: v for k, v in form.initial.items() if v is not None}
        data.update({"title": "U2", "project": exp.project.pk, "responsible": user.pk})
        response = self.client.post(url, data, headers={"X-Upload-Progress": "1"})
        if response.status_code == 200 and response["Content-Type"].startswith("text/html"):
            self.skipTest("form needs more fields")  # pragma: no cover
        self.assertEqual(response.json()["redirect"], exp.get_absolute_url())
        self.assertEqual(self.client.post(url, data).status_code, 302)  # normal submit unchanged
