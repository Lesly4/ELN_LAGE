# Projects existed before memberships, so nobody would see them after the
# upgrade. This gives existing projects their first members:
#   owner:  who created the project and who is responsible for it;
#   editor: who created or is responsible for one of its experiments (trash included).
# Owners can then add the rest of the lab on the project's Members page.

from django.db import migrations


def add_initial_members(apps, schema_editor):
    Project = apps.get_model("projects", "Project")
    Membership = apps.get_model("projects", "ProjectMembership")
    Experiment = apps.get_model("experiments", "Experiment")
    for project in Project.objects.all():
        roles = {project.created_by_id: "owner", project.responsible_id: "owner"}
        for created_by, responsible in Experiment.objects.filter(project=project).values_list("created_by_id", "responsible_id"):
            for user_id in (created_by, responsible):
                roles.setdefault(user_id, "editor")
        for user_id, role in roles.items():
            Membership.objects.get_or_create(project=project, user_id=user_id, defaults={"role": role})


class Migration(migrations.Migration):

    dependencies = [
        ("projects", "0002_memberships"),
        ("experiments", "0007_experiment_project"),
    ]

    operations = [migrations.RunPython(add_initial_members, migrations.RunPython.noop)]
