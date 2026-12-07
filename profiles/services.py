from django.db import transaction

from catalog.models import Skill
from profiles.models import DeclaredSkill, LearnerProfile


def get_or_create_profile(user) -> LearnerProfile:
    profile, _ = LearnerProfile.objects.get_or_create(user=user)
    return profile


def grouped_skills(profile: LearnerProfile) -> list[tuple[str, list[DeclaredSkill]]]:
    """Declared skills by skill-graph category (own skills last), strongest first."""
    groups: dict[str, list[DeclaredSkill]] = {}
    for d in profile.skills.select_related("skill", "skill__parent"):
        category = d.skill.parent.name if d.skill.parent else ("Other" if d.skill.is_official else "Your own skills")
        groups.setdefault(category, []).append(d)
    return sorted(groups.items(), key=lambda g: (g[0] == "Your own skills", g[0].lower()))


def resolve_skill(user, name: str) -> Skill:
    """Match a name to an official/visible skill, or create a private extended skill."""
    existing = Skill.objects.visible_to(user).filter(name__iexact=name).first()
    if existing:
        return existing
    skill, _ = Skill.objects.get_or_create(
        key=f"{Skill.extended_key(name)}-u{user.pk}",
        defaults={
            "name": name,
            "kind": Skill.Kind.EXTENDED,
            "origin": Skill.Origin.LEARNER,
            "owner": user,
        },
    )
    return skill


@transaction.atomic
def declare_skill(profile: LearnerProfile, name: str, level: int, years: int | None) -> DeclaredSkill:
    skill = resolve_skill(profile.user, name)
    declared, _ = DeclaredSkill.objects.update_or_create(
        profile=profile, skill=skill, defaults={"level": level, "years": years}
    )
    return declared
