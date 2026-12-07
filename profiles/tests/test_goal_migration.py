"""The goal split keeps existing profiles, briefings, analyses and plans."""

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase

BEFORE = [("profiles", "0002_learnerprofile_granularity_interview"), ("planning", "0003_path_analysis_cascade")]
AFTER = [("profiles", "0003_learning_goals"), ("planning", "0004_goal_scoped_planning")]


class GoalSplitMigrationTests(TransactionTestCase):
    def migrate(self, targets):
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate(targets)
        return executor.loader.project_state(targets).apps

    def tearDown(self):
        self.migrate(MigrationExecutor(connection).loader.graph.leaf_nodes())

    def test_existing_goal_becomes_the_first_learning_goal(self):
        apps = self.migrate(BEFORE)
        User = apps.get_model("auth", "User")
        Skill = apps.get_model("catalog", "Skill")
        Profile = apps.get_model("profiles", "LearnerProfile")
        Interview = apps.get_model("profiles", "Interview")
        GapAnalysis = apps.get_model("planning", "GapAnalysis")
        LearningPath = apps.get_model("planning", "LearningPath")
        Step = apps.get_model("planning", "Step")
        Module = apps.get_model("planning", "PathModule")

        user = User.objects.create(username="ana")
        profile = Profile.objects.create(
            user=user, current_role="Backend", goal="Ship Go services", weekly_hours=4,
            briefing="## Goal and scope", granularity="focused", preferences="Build first", constraints="Weekends",
        )
        profile.target_skills.set([Skill.objects.get(official_id=52)])
        Interview.objects.create(profile=profile, status="saved", briefing="## Goal and scope")
        analysis = GapAnalysis.objects.create(profile=profile, source="ai", goal_snapshot="Ship Go services")
        path = LearningPath.objects.create(profile=profile, analysis=analysis, version=1, source="ai", title="Go")
        module = Module.objects.create(path=path, order=0, title="M")
        Step.objects.create(path=path, module=module, key="a", order=0, kind="foundation", title="A",
                            objective="o", effort_hours=2, status="done")
        Profile.objects.create(user=User.objects.create(username="empty"))  # no goal: nothing to convert

        apps = self.migrate(AFTER)
        Profile = apps.get_model("profiles", "LearnerProfile")
        LearningGoal = apps.get_model("profiles", "LearningGoal")
        goal = LearningGoal.objects.get()
        profile = Profile.objects.get(user__username="ana")
        self.assertEqual(profile.active_goal_id, goal.pk)
        self.assertEqual(profile.preferences, "Build first")
        self.assertEqual(
            (goal.goal, goal.weekly_hours, goal.briefing, goal.granularity, goal.constraints, goal.status),
            ("Ship Go services", 4, "## Goal and scope", "focused", "Weekends", "in_progress"),
        )
        self.assertEqual(list(goal.target_skills.values_list("official_id", flat=True)), [52])
        self.assertEqual(goal.interviews.count(), 1)
        self.assertEqual(goal.analyses.get().pk, analysis.pk)
        self.assertEqual(goal.paths.get().steps.get().status, "done")
        self.assertFalse(LearningGoal.objects.filter(profile__user__username="empty").exists())
