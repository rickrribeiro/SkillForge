from django.contrib import admin

from catalog.models import Skill


@admin.register(Skill)
class SkillAdmin(admin.ModelAdmin):
    list_display = ["name", "key", "kind", "origin", "parent"]
    list_filter = ["kind", "origin"]
    search_fields = ["name", "key"]
