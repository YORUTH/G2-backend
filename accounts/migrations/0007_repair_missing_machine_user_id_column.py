from django.db import migrations


def ensure_machine_user_id_column(apps, schema_editor):
    User = apps.get_model("accounts", "User")
    table_name = User._meta.db_table
    with schema_editor.connection.cursor() as cursor:
        existing_columns = {
            column.name
            for column in schema_editor.connection.introspection.get_table_description(
                cursor, table_name
            )
        }

    if "machine_user_id" not in existing_columns:
        schema_editor.add_field(User, User._meta.get_field("machine_user_id"))

    for user in User.objects.filter(
        role__in=["receptionist", "trainer"],
        machine_user_id__isnull=True,
    ).iterator():
        user.machine_user_id = str(10000 + user.pk)
        user.save(update_fields=["machine_user_id"])


class Migration(migrations.Migration):
    dependencies = [("accounts", "0006_assign_existing_staff_scanner_ids")]

    operations = [
        migrations.RunPython(ensure_machine_user_id_column, migrations.RunPython.noop),
    ]
