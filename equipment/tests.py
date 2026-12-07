import json

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from projects.testing import default_project

from experiments.models import Entry, Experiment

from .models import Equipment, EquipmentSetting, EquipmentUsage

User = get_user_model()


def settings_post(rows, initial=0, **usage):
    """Build the POST data of the usage form: usage fields + settings formset."""
    data = {"purpose": "", "entry": "", "software_version": "", "notes": "", **usage,
            "settings-TOTAL_FORMS": str(len(rows)), "settings-INITIAL_FORMS": str(initial),
            "settings-MIN_NUM_FORMS": "0", "settings-MAX_NUM_FORMS": "1000"}
    for i, row in enumerate(rows):
        for key, value in row.items():
            data[f"settings-{i}-{key}"] = value
    return data


class EquipmentTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("hana", password="pw-test-123")
        self.client.force_login(self.user)
        self.experiment = Experiment.objects.create(project=default_project(), title="Imaging", responsible=self.user, created_by=self.user)
        self.confocal = Equipment.objects.create(
            name="Confocal C1Si", category="microscope", manufacturer="Nikon", model="C1Si",
            software="NIS-Elements", software_version="4.0", created_by=self.user,
        )
        self.add_url = reverse("equipment:usage_create", args=[self.experiment.pk])

    def add_usage(self, rows, **usage):
        return self.client.post(self.add_url, settings_post(rows, equipment=self.confocal.pk, **usage))

    def test_create_equipment_in_catalogue(self):
        response = self.client.post(reverse("equipment:create"), {
            "name": "Incubator 2", "category": "incubator", "in_service": "on",
        })
        eq = Equipment.objects.get(name="Incubator 2")
        self.assertRedirects(response, eq.get_absolute_url())
        self.assertEqual(eq.created_by, self.user)

    def test_add_usage_with_settings_ignores_empty_rows(self):
        response = self.add_usage([
            {"name": "Objective", "value": "60x oil", "unit": ""},
            {"name": "Z-step", "value": "0.5", "unit": "µm"},
            {"name": "", "value": "", "unit": ""},  # left empty
        ], purpose="confocal imaging")
        self.assertRedirects(response, f"{self.experiment.get_absolute_url()}#equipment")
        usage = EquipmentUsage.objects.get()
        self.assertEqual(usage.added_by, self.user)
        self.assertEqual([str(s) for s in usage.settings.all()], ["Objective = 60x oil", "Z-step = 0.5 µm"])
        page = self.client.get(self.experiment.get_absolute_url())
        self.assertContains(page, "Confocal C1Si")
        self.assertContains(page, "60x oil")

    def test_setting_needs_a_value(self):
        response = self.add_usage([{"name": "Z-step", "value": "", "unit": "µm"}])
        self.assertEqual(response.status_code, 200)  # form shown again with the error
        self.assertFalse(EquipmentUsage.objects.exists())

    def test_edit_usage_changes_and_deletes_settings(self):
        self.add_usage([{"name": "Objective", "value": "60x", "unit": ""}, {"name": "Gain", "value": "5", "unit": ""}])
        usage = EquipmentUsage.objects.get()
        s1, s2 = usage.settings.all()
        url = reverse("equipment:usage_update", args=[self.experiment.pk, usage.pk])
        self.client.post(url, settings_post([
            {"id": s1.pk, "name": "Objective", "value": "60x oil", "unit": ""},
            {"id": s2.pk, "name": "Gain", "value": "5", "unit": "", "DELETE": "on"},
        ], initial=2, equipment=self.confocal.pk))
        self.assertEqual([str(s) for s in usage.settings.all()], ["Objective = 60x oil"])

    def test_retired_equipment_not_offered_but_kept(self):
        self.add_usage([])
        self.confocal.in_service = False
        self.confocal.save()
        form = self.client.get(self.add_url).context["form"]
        self.assertNotIn(self.confocal, form.fields["equipment"].queryset)
        usage = EquipmentUsage.objects.get()
        edit = self.client.get(reverse("equipment:usage_update", args=[self.experiment.pk, usage.pk])).context["form"]
        self.assertIn(self.confocal, edit.fields["equipment"].queryset)

    def test_used_equipment_cannot_be_deleted(self):
        self.add_usage([])
        self.client.post(reverse("equipment:delete", args=[self.confocal.pk]))
        self.assertTrue(Equipment.objects.filter(pk=self.confocal.pk).exists())
        unused = Equipment.objects.create(name="Old balance", created_by=self.user)
        self.client.post(reverse("equipment:delete", args=[unused.pk]))
        self.assertFalse(Equipment.objects.filter(pk=unused.pk).exists())

    def test_remove_usage_keeps_catalogue(self):
        self.add_usage([{"name": "Objective", "value": "60x", "unit": ""}])
        usage = EquipmentUsage.objects.get()
        self.client.post(reverse("equipment:usage_delete", args=[self.experiment.pk, usage.pk]))
        self.assertFalse(EquipmentUsage.objects.exists())
        self.assertFalse(EquipmentSetting.objects.exists())
        self.assertTrue(Equipment.objects.exists())

    def test_entry_choices_limited_to_this_experiment(self):
        mine = Entry.objects.create(experiment=self.experiment, author=self.user, content="imaging day")
        other_exp = Experiment.objects.create(project=default_project(), title="Other", responsible=self.user, created_by=self.user)
        other = Entry.objects.create(experiment=other_exp, author=self.user, content="x")
        qs = self.client.get(self.add_url).context["form"].fields["entry"].queryset
        self.assertIn(mine, qs)
        self.assertNotIn(other, qs)

    def test_export_contains_equipment_and_settings(self):
        self.add_usage([{"name": "Z-step", "value": "0.5", "unit": "µm"}], software_version="5.2")
        response = self.client.get(reverse("experiments:export", args=[self.experiment.pk, "json"]))
        data = json.loads(response.content)
        eq = data["equipment"][0]
        self.assertEqual(eq["manufacturer"], "Nikon")
        self.assertEqual(eq["software_version"], "5.2")  # version used overrides catalogue
        self.assertEqual(eq["settings"], [{"name": "Z-step", "value": "0.5", "unit": "µm"}])
        pdf = self.client.get(reverse("experiments:export", args=[self.experiment.pk, "pdf"]))
        self.assertEqual(pdf.status_code, 200)

    def test_trashed_experiment_hides_usage_and_permanent_delete_cascades(self):
        self.add_usage([{"name": "Objective", "value": "60x", "unit": ""}])
        usage = EquipmentUsage.objects.get()
        self.experiment.move_to_trash(self.user)
        self.assertEqual(self.client.get(reverse("equipment:usage_update", args=[self.experiment.pk, usage.pk])).status_code, 404)
        detail = self.client.get(self.confocal.get_absolute_url())
        self.assertEqual(list(detail.context["usages"]), [])
        self.client.post(reverse("experiments:trash_delete", args=[self.experiment.pk]))
        self.assertFalse(EquipmentUsage.objects.exists())
        self.assertTrue(Equipment.objects.filter(pk=self.confocal.pk).exists())

    def test_catalogue_search_and_retired_filter(self):
        Equipment.objects.create(name="Old centrifuge", in_service=False, created_by=self.user)
        page = self.client.get(reverse("equipment:list"))
        self.assertEqual([e.name for e in page.context["equipment_list"]], ["Confocal C1Si"])
        page = self.client.get(reverse("equipment:list"), {"retired": "1", "q": "centri"})
        self.assertEqual([e.name for e in page.context["equipment_list"]], ["Old centrifuge"])
