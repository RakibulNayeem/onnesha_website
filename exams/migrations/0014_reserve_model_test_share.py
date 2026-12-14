from django.db import migrations


def forwards(apps, schema_editor):
    from exams.plans import reserve_for_model_tests
    reserve_for_model_tests(Question=apps.get_model("exams", "Question"))


class Migration(migrations.Migration):
    dependencies = [("exams", "0013_source_school_madrasa")]
    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
