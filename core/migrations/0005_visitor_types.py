from django.db import migrations

NAMES = ["Guest", "Delivery rider", "Ride or taxi", "Contractor or worker", "Service or repair"]


def seed(apps, schema_editor):
    VisitorType = apps.get_model("core", "VisitorType")
    VisitorType.objects.bulk_create(VisitorType(org_id=pk, name=n) for pk in apps.get_model("core", "Org").objects.values_list("pk", flat=True) for n in NAMES)


class Migration(migrations.Migration):
    dependencies = [("core", "0004_staff_access")]
    operations = [migrations.RunPython(seed, migrations.RunPython.noop)]
