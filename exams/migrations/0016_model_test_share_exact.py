from django.db import migrations


def forwards(apps, schema_editor):
    """Bring every chapter to exactly 40% held back: subjects imported entirely as model tests
    (Islam, BGS, Higher Math, Biology) release the rest to the bank and practice."""
    from exams.plans import reserve_for_model_tests
    reserve_for_model_tests(Question=apps.get_model("exams", "Question"))


class Migration(migrations.Migration):
    dependencies = [("exams", "0015_nctb_chapter_order")]
    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
