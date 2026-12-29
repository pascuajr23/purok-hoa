from django.db import migrations, models


def keep_printed_numbers(apps, schema_editor):
    """Receipts used to show the payment's own id. Those already handed out must stay true."""
    apps.get_model("core", "Payment").objects.exclude(source="").update(receipt_no=models.F("pk"))


class Migration(migrations.Migration):
    dependencies = [("core", "0005_visitor_types")]

    operations = [
        migrations.AddField("payment", "receipt_no", models.PositiveIntegerField("portal receipt no.", editable=False, null=True)),
        migrations.RunPython(keep_printed_numbers, migrations.RunPython.noop),
        migrations.AddConstraint("payment", models.UniqueConstraint(fields=("org", "receipt_no"), name="one_payment_per_receipt")),
    ]
