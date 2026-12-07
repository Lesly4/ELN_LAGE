# Every experiment now belongs to a project (Project 1 -> N Experiment).
#
# Three steps, because existing experiments have no project yet:
#   1. add the column, allowing empty values;
#   2. file every existing experiment (trash included) in a project called
#      "General" (identifier PRJ-GENERAL), which can be renamed afterwards;
#   3. make the column required.

import django.db.models.deletion
from django.db import migrations, models


def file_existing_experiments(apps, schema_editor):
    Experiment = apps.get_model("experiments", "Experiment")
    Project = apps.get_model("projects", "Project")
    orphans = Experiment.objects.filter(project__isnull=True)  # historical model: trash included
    first = orphans.order_by("created_at").first()
    if first is None:
        return  # empty database: nothing to file
    project = Project.objects.create(
        identifier="PRJ-GENERAL",
        title="General",
        description="Experiments recorded before projects existed. Rename this project or move them.",
        status="active",
        responsible_id=first.responsible_id,
        created_by_id=first.created_by_id,
        start_date=first.start_date,
    )
    orphans.update(project=project)


def unfile_experiments(apps, schema_editor):
    # Going back: the column disappears anyway; just remove the General project.
    Experiment = apps.get_model("experiments", "Experiment")
    Project = apps.get_model("projects", "Project")
    Experiment.objects.update(project=None)
    Project.objects.filter(identifier="PRJ-GENERAL").delete()


class Migration(migrations.Migration):

    dependencies = [
        ("experiments", "0006_flexible_identifier"),
        ("projects", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="experiment",
            name="project",
            field=models.ForeignKey(
                help_text="The project this experiment belongs to.",
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="experiments",
                to="projects.project",
            ),
        ),
        migrations.RunPython(file_existing_experiments, unfile_experiments),
        migrations.AlterField(
            model_name="experiment",
            name="project",
            field=models.ForeignKey(
                help_text="The project this experiment belongs to.",
                on_delete=django.db.models.deletion.PROTECT,
                related_name="experiments",
                to="projects.project",
            ),
        ),
    ]
