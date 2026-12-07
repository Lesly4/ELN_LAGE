import datetime

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from experiments.models import Experiment

from .forms import ProjectForm
from .models import Project, ProjectMembership

User = get_user_model()


class ProjectTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("pi", password="pw-test-123")
        self.client.force_login(self.user)

    def project(self, identifier="", **extra):
        project = Project.objects.create(identifier=identifier, title=extra.pop("title", "Liver stress"),
                                         responsible=self.user, created_by=self.user,
                                         start_date=datetime.date(2026, 3, 1), **extra)
        ProjectMembership.objects.create(project=project, user=self.user, role="owner")
        return project

    def experiment(self, project, title="E", **extra):
        return Experiment.objects.create(project=project, title=title, responsible=self.user,
                                         created_by=self.user, **extra)

    def test_identifier_generated_or_chosen(self):
        self.assertEqual(self.project().identifier, "PRJ-2026-001")
        self.assertEqual(self.project("LIVER-OX").identifier, "LIVER-OX")
        self.assertEqual(self.project().identifier, "PRJ-2026-002")

    def test_duplicate_identifier_refused_ignoring_case(self):
        self.project("LIVER-OX")
        form = ProjectForm(data={"identifier": "liver-ox", "title": "X", "status": "active",
                                 "responsible": self.user.pk, "start_date": "2026-03-01"})
        self.assertFalse(form.is_valid())
        self.assertIn("identifier", form.errors)

    def test_create_project_then_experiment_inside_it(self):
        response = self.client.post(reverse("projects:create"), {
            "identifier": "", "title": "HuH7 oxidative stress", "status": "active",
            "responsible": self.user.pk, "start_date": "2026-03-01"})
        project = Project.objects.get()
        self.assertRedirects(response, project.get_absolute_url())
        self.assertEqual(project.created_by, self.user)
        # "New experiment" on the project page pre-selects the project.
        page = self.client.get(reverse("experiments:create") + f"?project={project.pk}")
        self.assertEqual(page.context["form"].initial["project"], project)
        response = self.client.post(reverse("experiments:create"), {
            "project": project.pk, "title": "Run 1", "status": "planned",
            "responsible": self.user.pk, "start_date": "2026-03-03"})
        experiment = Experiment.objects.get()
        self.assertEqual(experiment.project, project)
        self.assertRedirects(response, experiment.get_absolute_url())

    def test_experiment_requires_a_project(self):
        response = self.client.post(reverse("experiments:create"), {
            "title": "Run 1", "status": "planned", "responsible": self.user.pk, "start_date": "2026-03-03"})
        self.assertEqual(response.status_code, 200)
        self.assertIn("project", response.context["form"].errors)
        self.assertFalse(Experiment.objects.exists())

    def test_project_page_lists_only_its_active_experiments(self):
        mine, other = self.project("A"), self.project("B")
        self.experiment(mine, "Visible run")
        self.experiment(other, "Other project run")
        self.experiment(mine, "Trashed run").move_to_trash(self.user)
        page = self.client.get(mine.get_absolute_url())
        # (the sidebar's "Recent" list shows all projects, so check the table itself)
        self.assertEqual([e.title for e in page.context["experiments"]], ["Visible run"])
        self.assertContains(page, "in the <a")  # note about the trashed experiment
        listing = self.client.get(reverse("projects:list"))
        counts = {p.identifier: p.experiment_count for p in listing.context["project_list"]}
        self.assertEqual(counts, {"A": 1, "B": 1})

    def test_experiment_can_move_to_another_project(self):
        first, second = self.project("A"), self.project("B")
        experiment = self.experiment(first)
        response = self.client.post(reverse("experiments:update", args=[experiment.pk]), {
            "project": second.pk, "identifier": experiment.identifier, "title": "E", "status": "planned",
            "responsible": self.user.pk, "start_date": "2026-03-03"})
        self.assertRedirects(response, experiment.get_absolute_url())
        experiment.refresh_from_db()
        self.assertEqual(experiment.project, second)

    def test_project_with_experiments_cannot_be_deleted(self):
        project = self.project("A")
        self.experiment(project).move_to_trash(self.user)  # even only in the trash
        response = self.client.post(reverse("projects:delete", args=[project.pk]))
        self.assertEqual(response.status_code, 400)
        self.assertTrue(Project.objects.filter(pk=project.pk).exists())

    def test_empty_project_can_be_deleted(self):
        project = self.project("A")
        response = self.client.post(reverse("projects:delete", args=[project.pk]))
        self.assertRedirects(response, reverse("projects:list"))
        self.assertFalse(Project.objects.exists())

    def test_archived_projects_hidden_by_default(self):
        self.project("OLD", status=Project.Status.ARCHIVED)
        self.project("NEW")
        listed = [p.identifier for p in self.client.get(reverse("projects:list")).context["project_list"]]
        self.assertEqual(listed, ["NEW"])
        listed = [p.identifier for p in self.client.get(reverse("projects:list") + "?archived=1").context["project_list"]]
        self.assertEqual(sorted(listed), ["NEW", "OLD"])

    def test_export_contains_the_project(self):
        experiment = self.experiment(self.project("LIVER-OX"))
        data = self.client.get(reverse("experiments:export", args=[experiment.pk, "json"])).json()
        self.assertEqual(data["project"]["identifier"], "LIVER-OX")
        self.assertEqual(data["export"]["format_version"], "1.6")
        pdf = self.client.get(reverse("experiments:export", args=[experiment.pk, "pdf"]))
        self.assertTrue(pdf.content.startswith(b"%PDF"))

    def test_login_required(self):
        self.client.logout()
        response = self.client.get(reverse("projects:list"))
        self.assertEqual(response.status_code, 302)


class SidebarTreeTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("tree", password="pw-test-123")
        self.client.force_login(self.user)
        self.a = Project.objects.create(identifier="A", title="Alpha", responsible=self.user, created_by=self.user)
        self.b = Project.objects.create(identifier="B", title="Beta", responsible=self.user, created_by=self.user)
        z = Project.objects.create(identifier="Z", title="Old", status=Project.Status.ARCHIVED,
                                   responsible=self.user, created_by=self.user)
        for project in (self.a, self.b, z):
            ProjectMembership.objects.create(project=project, user=self.user, role="owner")
        self.exp = Experiment.objects.create(project=self.a, identifier="A-1", title="First run",
                                             responsible=self.user, created_by=self.user)

    def test_tree_groups_experiments_by_project_and_hides_archived(self):
        page = self.client.get(reverse("projects:list"))
        tree = {p.identifier: [e.identifier for e in p.sidebar_experiments] for p in page.context["sidebar_projects"]}
        self.assertEqual(tree, {"A": ["A-1"], "B": []})

    def test_current_project_is_open_and_experiment_highlighted(self):
        html = self.client.get(self.exp.get_absolute_url()).content.decode()
        self.assertIn(f'<ul class="tree-children" id="tree-{self.a.pk}" >', html)  # open (no "hidden")
        self.assertIn(f'id="tree-{self.b.pk}" hidden', html)  # other project closed
        self.assertIn('class="tree-exp active"', html)

    def test_trashed_experiments_are_not_in_the_tree(self):
        self.exp.move_to_trash(self.user)
        page = self.client.get(reverse("projects:list"))
        self.assertEqual([e for p in page.context["sidebar_projects"] for e in p.sidebar_experiments], [])


# ---- Members and permissions (Step 24) ----
import shutil
import tempfile

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings

from equipment.models import Equipment
from experiments.models import Attachment, Entry, Sample

PERM_MEDIA = tempfile.mkdtemp()


@override_settings(MEDIA_ROOT=PERM_MEDIA)
class PermissionTests(TestCase):
    """One project, four people: owner, editor, viewer and an outsider."""

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(PERM_MEDIA, ignore_errors=True)
        super().tearDownClass()

    def setUp(self):
        make = User.objects.create_user
        self.owner, self.editor = make("olga", password="pw-test-123"), make("ed", password="pw-test-123")
        self.viewer, self.outsider = make("vic", password="pw-test-123"), make("out", password="pw-test-123")
        self.client.force_login(self.owner)
        self.client.post(reverse("projects:create"), {"identifier": "SECRET", "title": "Secret project",
                                                      "status": "active", "responsible": self.owner.pk,
                                                      "start_date": "2026-03-01"})
        self.project = Project.objects.get()
        for user, role in ((self.editor, "editor"), (self.viewer, "viewer")):
            ProjectMembership.objects.create(project=self.project, user=user, role=role)
        self.exp = Experiment.objects.create(project=self.project, identifier="S-1", title="Hidden run",
                                             responsible=self.owner, created_by=self.owner)
        self.entry = Entry.objects.create(experiment=self.exp, author=self.owner, content="secret data")
        self.sample = Sample.objects.create(experiment=self.exp, label="S1")
        self.client.post(reverse("experiments:attachment_upload", args=[self.exp.pk]),
                         {"files": [SimpleUploadedFile("d.csv", b"1,2")], "category": "raw_data", "description": ""})
        self.file = Attachment.objects.get()
        self.equipment = Equipment.objects.create(name="Confocal", created_by=self.owner)

    def as_(self, user):
        self.client.force_login(user)

    def read_urls(self):
        pk = self.exp.pk
        return [reverse("experiments:detail", args=[pk]),
                reverse("experiments:export", args=[pk, "json"]),
                reverse("experiments:export", args=[pk, "pdf"]),
                reverse("experiments:attachment_download", args=[pk, self.file.pk]),
                reverse("projects:detail", args=[self.project.pk])]

    def write_urls(self):
        pk = self.exp.pk
        return [reverse("experiments:update", args=[pk]),
                reverse("experiments:entry_create", args=[pk]),
                reverse("experiments:entry_update", args=[pk, self.entry.pk]),
                reverse("experiments:entry_delete", args=[pk, self.entry.pk]),
                reverse("experiments:sample_create", args=[pk]),
                reverse("experiments:sample_update", args=[pk, self.sample.pk]),
                reverse("experiments:sample_delete", args=[pk, self.sample.pk]),
                reverse("experiments:attachment_upload", args=[pk]),
                reverse("experiments:attachment_update", args=[pk, self.file.pk]),
                reverse("experiments:attachment_delete", args=[pk, self.file.pk]),
                reverse("experiments:move_to_trash", args=[pk]),
                reverse("equipment:usage_create", args=[pk])]

    def test_creator_becomes_owner(self):
        self.assertEqual(ProjectMembership.objects.get(project=self.project, user=self.owner).role, "owner")

    def test_outsider_sees_nothing(self):
        self.as_(self.outsider)
        for url in self.read_urls() + self.write_urls():
            self.assertEqual(self.client.get(url).status_code, 404, url)
        self.assertEqual(self.client.post(reverse("experiments:entry_create", args=[self.exp.pk]),
                                          {"entry_type": "note", "content": "x"}).status_code, 404)
        self.assertEqual(self.client.post(reverse("experiments:entry_image_upload", args=[self.exp.pk])).status_code, 404)
        self.assertEqual(list(self.client.get(reverse("projects:list")).context["project_list"]), [])
        self.assertEqual(list(self.client.get(reverse("experiments:list")).context["experiment_list"]), [])
        page = self.client.get(reverse("experiments:list"))
        self.assertEqual(list(page.context["sidebar_projects"]), [])
        self.assertNotContains(page, "Hidden run")
        # The equipment page does not reveal the experiment either.
        from equipment.models import EquipmentUsage
        EquipmentUsage.objects.create(equipment=self.equipment, experiment=self.exp, added_by=self.owner)
        detail = self.client.get(reverse("equipment:detail", args=[self.equipment.pk]))
        self.assertEqual(list(detail.context["usages"]), [])

    def test_viewer_reads_but_cannot_change(self):
        self.as_(self.viewer)
        for url in self.read_urls():
            self.assertEqual(self.client.get(url).status_code, 200, url)
        for url in self.write_urls():
            self.assertEqual(self.client.get(url).status_code, 403, url)
        response = self.client.post(reverse("experiments:entry_create", args=[self.exp.pk]),
                                    {"entry_type": "note", "content": "x"})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(Entry.objects.count(), 1)
        page = self.client.get(self.exp.get_absolute_url())
        self.assertContains(page, "Read only")
        self.assertNotContains(page, reverse("experiments:entry_update", args=[self.exp.pk, self.entry.pk]))
        self.assertNotContains(page, 'id="modal-entry"')
        # Cannot create an experiment in this project.
        form = self.client.get(reverse("experiments:create")).context["form"]
        self.assertNotIn(self.project, form.fields["project"].queryset)

    def test_editor_writes_but_cannot_manage_project(self):
        self.as_(self.editor)
        for url in self.write_urls():
            self.assertEqual(self.client.get(url).status_code, 200, url)
        for url in (reverse("projects:update", args=[self.project.pk]),
                    reverse("projects:delete", args=[self.project.pk]),
                    reverse("projects:members", args=[self.project.pk])):
            self.assertEqual(self.client.get(url).status_code, 403, url)
        # Trash: editor may move to trash and restore, not delete for good.
        self.client.post(reverse("experiments:move_to_trash", args=[self.exp.pk]))
        self.assertEqual(self.client.get(reverse("experiments:trash_delete", args=[self.exp.pk])).status_code, 403)
        self.client.post(reverse("experiments:trash_empty"))
        self.assertTrue(Experiment.all_objects.filter(pk=self.exp.pk).exists())
        self.client.post(reverse("experiments:trash_restore", args=[self.exp.pk]))
        self.assertFalse(Experiment.all_objects.get(pk=self.exp.pk).is_deleted)

    def test_owner_manages_members(self):
        url = reverse("projects:members", args=[self.project.pk])
        self.client.post(url, {"action": "add", "user": self.outsider.pk, "role": "viewer"})
        self.assertEqual(ProjectMembership.objects.get(project=self.project, user=self.outsider).role, "viewer")
        m = ProjectMembership.objects.get(project=self.project, user=self.outsider)
        self.client.post(url, {"action": "role", "membership": m.pk, "role": "editor"})
        m.refresh_from_db()
        self.assertEqual(m.role, "editor")
        self.client.post(url, {"action": "remove", "membership": m.pk})
        self.assertFalse(ProjectMembership.objects.filter(pk=m.pk).exists())

    def test_last_owner_cannot_leave_or_be_demoted(self):
        url = reverse("projects:members", args=[self.project.pk])
        mine = ProjectMembership.objects.get(project=self.project, user=self.owner)
        self.client.post(url, {"action": "role", "membership": mine.pk, "role": "viewer"})
        self.client.post(url, {"action": "remove", "membership": mine.pk})
        mine.refresh_from_db()
        self.assertEqual(mine.role, "owner")

    def test_experiment_cannot_move_to_a_project_without_write_access(self):
        other = Project.objects.create(identifier="OTHER", title="Other", responsible=self.outsider, created_by=self.outsider)
        ProjectMembership.objects.create(project=other, user=self.editor, role="viewer")
        self.as_(self.editor)
        response = self.client.post(reverse("experiments:update", args=[self.exp.pk]), {
            "project": other.pk, "identifier": "S-1", "title": "Hidden run", "status": "planned",
            "responsible": self.owner.pk, "start_date": "2026-03-03"})
        self.assertEqual(response.status_code, 200)  # form error, not saved
        self.assertIn("project", response.context["form"].errors)
        self.exp.refresh_from_db()
        self.assertEqual(self.exp.project, self.project)

    def test_superuser_sees_everything(self):
        admin = User.objects.create_superuser("root", password="pw-test-123")
        self.as_(admin)
        for url in self.read_urls():
            self.assertEqual(self.client.get(url).status_code, 200, url)

    def test_trash_only_lists_own_projects(self):
        self.exp.move_to_trash(self.owner)
        self.as_(self.outsider)
        self.assertEqual(list(self.client.get(reverse("experiments:trash")).context["experiments"]), [])
        self.assertEqual(self.client.post(reverse("experiments:trash_restore", args=[self.exp.pk])).status_code, 404)
        self.client.post(reverse("experiments:trash_empty"))
        self.assertTrue(Experiment.all_objects.filter(pk=self.exp.pk).exists())
