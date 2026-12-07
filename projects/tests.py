import datetime

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from experiments.models import Experiment

from .forms import ProjectForm
from .models import Project

User = get_user_model()


class ProjectTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("pi", password="pw-test-123")
        self.client.force_login(self.user)

    def project(self, identifier="", **extra):
        return Project.objects.create(identifier=identifier, title=extra.pop("title", "Liver stress"),
                                      responsible=self.user, created_by=self.user,
                                      start_date=datetime.date(2026, 3, 1), **extra)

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
        Project.objects.create(identifier="Z", title="Old", status=Project.Status.ARCHIVED,
                               responsible=self.user, created_by=self.user)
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
