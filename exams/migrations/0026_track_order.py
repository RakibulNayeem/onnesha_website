from django.db import migrations


def reorder(apps, schema_editor):
    Track = apps.get_model("exams", "Track")
    for order, slug in enumerate(("hsc", "ssc", "c8", "c7", "c6", "admission", "job"), 1):
        Track.objects.filter(slug=slug).update(order=order)


class Migration(migrations.Migration):
    dependencies = [("exams", "0025_finance_expansion")]
    operations = [migrations.RunPython(reorder, migrations.RunPython.noop)]
