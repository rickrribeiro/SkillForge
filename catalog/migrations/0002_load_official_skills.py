from django.db import migrations


def load(apps, schema_editor):
    from catalog.taxonomy import load_official_skills

    load_official_skills(apps.get_model("catalog", "Skill"))


class Migration(migrations.Migration):
    dependencies = [("catalog", "0001_skill")]
    operations = [migrations.RunPython(load, migrations.RunPython.noop)]
