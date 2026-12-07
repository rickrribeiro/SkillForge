"""Split the learning goal out of the developer profile.

Every profile that already had a goal, an interview or an analysis gets one
LearningGoal carrying its goal fields, briefing and interviews; it becomes the
profile's active goal. General learning preferences stay on the profile.
"""

import django.core.validators
import django.db.models.deletion
from django.db import migrations, models


def copy_goals(apps, schema_editor):
    LearnerProfile = apps.get_model("profiles", "LearnerProfile")
    LearningGoal = apps.get_model("profiles", "LearningGoal")
    Interview = apps.get_model("profiles", "Interview")
    LearningPath = apps.get_model("planning", "LearningPath")
    GapAnalysis = apps.get_model("planning", "GapAnalysis")
    for profile in LearnerProfile.objects.all():
        has_work = (
            Interview.objects.filter(profile=profile).exists()
            or GapAnalysis.objects.filter(profile=profile).exists()
        )
        if not profile.goal.strip() and not has_work:
            continue
        targets = list(profile.target_skills.all())
        name = (
            ", ".join(s.name for s in targets[:3])
            or " ".join(profile.goal.split()[:8])
            or "My learning goal"
        )
        goal = LearningGoal.objects.create(
            profile=profile,
            name=name[:120],
            status="in_progress" if LearningPath.objects.filter(profile=profile, is_active=True).exists() else "planning",
            goal_type=profile.goal_type,
            goal=profile.goal,
            weekly_hours=profile.weekly_hours,
            constraints=profile.constraints,
            granularity=profile.granularity,
            briefing=profile.briefing,
        )
        goal.target_skills.set(targets)
        Interview.objects.filter(profile=profile).update(goal=goal)
        profile.active_goal = goal
        profile.save(update_fields=["active_goal"])


class Migration(migrations.Migration):
    dependencies = [
        ("catalog", "0002_load_official_skills"),
        ("planning", "0003_path_analysis_cascade"),
        ("profiles", "0002_learnerprofile_granularity_interview"),
    ]

    operations = [
        migrations.CreateModel(
            name="LearningGoal",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("name", models.CharField(max_length=120)),
                ("status", models.CharField(choices=[("planning", "Planning"), ("in_progress", "In progress"), ("paused", "Paused"), ("completed", "Completed"), ("archived", "Archived")], default="planning", max_length=12)),
                ("goal_type", models.CharField(choices=[("new_stack", "Learn a new stack"), ("new_role", "Move into a new role"), ("project", "Build a specific project"), ("specialization", "Deepen a specialization")], default="new_stack", max_length=20)),
                ("goal", models.TextField(blank=True, help_text="What you want to be able to do.")),
                ("weekly_hours", models.DecimalField(decimal_places=1, default=6, max_digits=4, validators=[django.core.validators.MinValueValidator(1), django.core.validators.MaxValueValidator(60)])),
                ("preferences", models.TextField(blank=True, help_text="How you want to learn for this goal.")),
                ("constraints", models.TextField(blank=True, help_text="Deadlines, tools you must use, limits.")),
                ("granularity", models.CharField(choices=[("focused", "Focused — only what the goal needs"), ("balanced", "Balanced"), ("extensive", "Extensive — broader and deeper")], default="balanced", max_length=10)),
                ("briefing", models.TextField(blank=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("profile", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="goals", to="profiles.learnerprofile")),
                ("target_skills", models.ManyToManyField(blank=True, help_text="Skills from the graph the goal is about (optional, helps the analysis).", related_name="targeted_by_goals", to="catalog.skill")),
            ],
            options={"ordering": ["-updated_at"]},
        ),
        migrations.AddField(
            model_name="learnerprofile",
            name="active_goal",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="+", to="profiles.learninggoal"),
        ),
        migrations.AddField(
            model_name="interview",
            name="goal",
            field=models.ForeignKey(null=True, on_delete=django.db.models.deletion.CASCADE, related_name="interviews", to="profiles.learninggoal"),
        ),
        migrations.RunPython(copy_goals, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="interview",
            name="goal",
            field=models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="interviews", to="profiles.learninggoal"),
        ),
        migrations.RemoveField(model_name="interview", name="profile"),
        migrations.AlterField(
            model_name="learnerprofile",
            name="preferences",
            field=models.TextField(blank=True, help_text="How you generally like to learn."),
        ),
        *[
            migrations.RemoveField(model_name="learnerprofile", name=f)
            for f in ("goal_type", "goal", "target_skills", "weekly_hours", "constraints", "granularity", "briefing")
        ],
    ]
