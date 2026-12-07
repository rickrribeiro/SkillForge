"""Analyses, paths and proposals belong to a learning goal instead of the profile."""

import django.db.models.deletion
from django.db import migrations, models

MODELS = ("gapanalysis", "learningpath", "pathproposal")


def assign_goals(apps, schema_editor):
    LearningGoal = apps.get_model("profiles", "LearningGoal")
    goal_of = {g.profile_id: g.pk for g in LearningGoal.objects.all()}
    for name in MODELS:
        model = apps.get_model("planning", name)
        for obj in model.objects.all():
            obj.goal_id = goal_of[obj.profile_id]
            obj.save(update_fields=["goal"])


def fk(related_name, null):
    return models.ForeignKey(
        null=null, on_delete=django.db.models.deletion.CASCADE, related_name=related_name, to="profiles.learninggoal"
    )


RELATED = {"gapanalysis": "analyses", "learningpath": "paths", "pathproposal": "proposals"}


class Migration(migrations.Migration):
    dependencies = [
        ("planning", "0003_path_analysis_cascade"),
        ("profiles", "0003_learning_goals"),
    ]

    operations = [
        migrations.RemoveConstraint(model_name="gapanalysis", name="one_current_analysis_per_profile"),
        migrations.RemoveConstraint(model_name="learningpath", name="unique_path_version"),
        migrations.RemoveConstraint(model_name="learningpath", name="one_active_path"),
        *[migrations.AddField(model_name=m, name="goal", field=fk(RELATED[m], True)) for m in MODELS],
        migrations.RunPython(assign_goals, migrations.RunPython.noop),
        *[migrations.AlterField(model_name=m, name="goal", field=fk(RELATED[m], False)) for m in MODELS],
        *[migrations.RemoveField(model_name=m, name="profile") for m in MODELS],
        migrations.AddConstraint(
            model_name="gapanalysis",
            constraint=models.UniqueConstraint(condition=models.Q(("is_current", True)), fields=("goal",), name="one_current_analysis_per_goal"),
        ),
        migrations.AddConstraint(
            model_name="learningpath",
            constraint=models.UniqueConstraint(fields=("goal", "version"), name="unique_goal_path_version"),
        ),
        migrations.AddConstraint(
            model_name="learningpath",
            constraint=models.UniqueConstraint(condition=models.Q(("is_active", True)), fields=("goal",), name="one_active_path_per_goal"),
        ),
    ]
