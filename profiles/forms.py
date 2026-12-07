from django import forms

from catalog.models import Skill
from profiles.models import DeclaredSkill, LearnerProfile


class ProfileForm(forms.ModelForm):
    class Meta:
        model = LearnerProfile
        fields = [
            "current_role",
            "years_experience",
            "experience_summary",
            "goal_type",
            "goal",
            "target_skills",
            "weekly_hours",
            "preferences",
            "constraints",
        ]
        widgets = {
            "experience_summary": forms.Textarea(attrs={"rows": 4}),
            "goal": forms.Textarea(attrs={"rows": 3}),
            "preferences": forms.Textarea(attrs={"rows": 2}),
            "constraints": forms.Textarea(attrs={"rows": 2}),
            "target_skills": forms.SelectMultiple(attrs={"size": 8}),
        }
        labels = {"weekly_hours": "Hours per week", "goal": "Learning goal"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        user = self.instance.user
        self.fields["target_skills"].queryset = Skill.objects.visible_to(user)
        self.fields["goal"].required = True
        for field in self.fields.values():
            field.widget.attrs.setdefault("class", "input")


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
