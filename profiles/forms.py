from django import forms

from catalog.models import Skill
from profiles.models import DeclaredSkill, LearnerProfile, LearningGoal


class ProfileForm(forms.ModelForm):
    class Meta:
        model = LearnerProfile
        fields = ["current_role", "years_experience", "experience_summary", "preferences"]
        widgets = {
            "experience_summary": forms.Textarea(attrs={"rows": 4}),
            "preferences": forms.Textarea(attrs={"rows": 2}),
        }
        labels = {"preferences": "General learning preferences"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs.setdefault("class", "input")


class GoalForm(forms.ModelForm):
    class Meta:
        model = LearningGoal
        fields = ["name", "goal_type", "goal", "target_skills", "weekly_hours", "preferences", "constraints"]
        widgets = {
            "goal": forms.Textarea(attrs={"rows": 3}),
            "preferences": forms.Textarea(attrs={"rows": 2}),
            "constraints": forms.Textarea(attrs={"rows": 2}),
            "target_skills": forms.SelectMultiple(attrs={"size": 8, "data-chips": "Search the skill graph…"}),
        }
        labels = {
            "name": "Name",
            "goal": "What you want to be able to do",
            "weekly_hours": "Hours per week",
            "preferences": "Preferences for this goal",
        }

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["target_skills"].queryset = Skill.objects.visible_to(user)
        self.fields["goal"].required = True
        self.fields["name"].required = False
        self.fields["name"].help_text = "Optional. Defaults to the target skills."
        self.fields["goal"].help_text = "The role, project or capability you are aiming for, not only the technology."
        for field in self.fields.values():
            field.widget.attrs.setdefault("class", "input")

    def clean(self):
        data = super().clean()
        if not (data.get("name") or "").strip():
            targets = data.get("target_skills") or []
            data["name"] = (", ".join(s.name for s in list(targets)[:3]) or " ".join((data.get("goal") or "").split()[:6]))[:120] or "Learning goal"
        return data


class RenameGoalForm(forms.ModelForm):
    class Meta:
        model = LearningGoal
        fields = ["name"]


class DeclaredSkillForm(forms.Form):
    """Add a skill by name: official skills are matched, anything else becomes extended."""

    name = forms.CharField(max_length=120)
    level = forms.TypedChoiceField(
        choices=DeclaredSkill.Level.choices, coerce=int, initial=DeclaredSkill.Level.INTERMEDIATE
    )
    years = forms.IntegerField(min_value=0, max_value=50, required=False)

    def clean_name(self):
        name = " ".join(self.cleaned_data["name"].split())
        if not name:
            raise forms.ValidationError("Enter a skill name.")
        return name


class SkillLevelForm(forms.ModelForm):
    class Meta:
        model = DeclaredSkill
        fields = ["level", "years"]
