from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from catalog.models import Skill
from profiles.models import DeclaredSkill, LearnerProfile

User = get_user_model()


class ProfileTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("ana", password="pw-12345-x")
        self.client.force_login(self.user)

    def test_profile_is_persisted(self):
        response = self.client.post(
            reverse("profile"),
            {
                "current_role": "Senior backend engineer",
                "years_experience": 8,
                "goal_type": "new_stack",
                "goal": "Become productive in Go backend services",
                "target_skills": [Skill.objects.get(official_id=52).pk],
                "weekly_hours": "6",
            },
        )
        self.assertRedirects(response, reverse("profile"))
        profile = LearnerProfile.objects.get(user=self.user)
        self.assertEqual(profile.goal, "Become productive in Go backend services")
        self.assertEqual(list(profile.target_skills.values_list("official_id", flat=True)), [52])

    def test_known_name_maps_to_official_skill(self):
        self.client.post(reverse("profile_skill_add"), {"name": "node.js", "level": 4})
        declared = DeclaredSkill.objects.get(profile__user=self.user)
        self.assertEqual(declared.skill.official_id, 33)
        self.assertEqual(declared.level, 4)

    def test_unknown_name_becomes_private_extended_skill(self):
        self.client.post(reverse("profile_skill_add"), {"name": "gRPC", "level": 2})
        skill = DeclaredSkill.objects.get(profile__user=self.user).skill
        self.assertEqual(skill.kind, Skill.Kind.EXTENDED)
        self.assertTrue(skill.key.startswith("x-"))
        other = User.objects.create_user("bo", password="pw-12345-x")
        self.assertFalse(Skill.objects.visible_to(other).filter(pk=skill.pk).exists())

    def test_cannot_edit_another_users_skill(self):
        other = User.objects.create_user("bo", password="pw-12345-x")
        profile = LearnerProfile.objects.create(user=other)
        declared = DeclaredSkill.objects.create(profile=profile, skill=Skill.objects.get(official_id=52))
        response = self.client.post(reverse("profile_skill_remove", args=[declared.pk]))
        self.assertEqual(response.status_code, 404)
        self.assertTrue(DeclaredSkill.objects.filter(pk=declared.pk).exists())

    def test_pages_require_login(self):
        self.client.logout()
        self.assertEqual(self.client.get(reverse("profile")).status_code, 302)


class DemoSeedTests(TestCase):
    def test_seed_can_be_rerun_after_the_demo_learner_has_a_plan(self):
        from django.core.management import call_command

        call_command("seed_demo", verbosity=0)
        user = User.objects.get(username="demo")
        self.client.force_login(user)
        self.client.post(reverse("gap_run"), {"mode": "graph"})
        self.client.post(reverse("path_propose"), {"mode": "graph"})
        from planning.models import PathProposal

        proposal = PathProposal.objects.get()
        self.client.post(reverse("path_proposal_decide", args=[proposal.pk]), {"decision": "apply"})
        call_command("seed_demo", verbosity=0)
        self.assertFalse(PathProposal.objects.exists())
