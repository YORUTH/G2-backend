from django.db import migrations


def assign_staff_scanner_ids(apps, schema_editor):
    User = apps.get_model("accounts", "User")
    for user in User.objects.filter(
        role__in=["receptionist", "trainer"],
        machine_user_id__isnull=True,
    ).iterator():
        user.machine_user_id = str(10000 + user.pk)
        user.save(update_fields=["machine_user_id"])


def reverse_staff_scanner_ids(apps, schema_editor):
    User = apps.get_model("accounts", "User")
    User.objects.filter(role__in=["receptionist", "trainer"]).update(machine_user_id=None)


class Migration(migrations.Migration):
    dependencies = [("accounts", "0005_user_machine_user_id")]

    operations = [
        migrations.RunPython(assign_staff_scanner_ids, reverse_staff_scanner_ids),
    ]