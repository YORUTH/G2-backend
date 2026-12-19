import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


def copy_existing_scanner_ids(apps, schema_editor):
    User = apps.get_model("accounts", "User")
    connection = schema_editor.connection
    quote = connection.ops.quote_name
    user_table = User._meta.db_table
    identity_table = "accounts_staffscanneridentity"

    with connection.cursor() as cursor:
        columns = {
            column.name
            for column in connection.introspection.get_table_description(cursor, user_table)
        }
        if "machine_user_id" not in columns:
            return
        cursor.execute(
            f"SELECT id, machine_user_id FROM {quote(user_table)} "
            "WHERE machine_user_id IS NOT NULL AND machine_user_id <> ''"
        )
        for user_id, machine_user_id in cursor.fetchall():
            cursor.execute(
                f"INSERT INTO {quote(identity_table)} (user_id, machine_user_id) "
                "VALUES (%s, %s) ON CONFLICT DO NOTHING",
                [user_id, machine_user_id],
            )


def drop_old_user_scanner_column(apps, schema_editor):
    User = apps.get_model("accounts", "User")
    connection = schema_editor.connection
    quote = connection.ops.quote_name
    with connection.cursor() as cursor:
        columns = {
            column.name
            for column in connection.introspection.get_table_description(cursor, User._meta.db_table)
        }
        if "machine_user_id" in columns:
            cursor.execute(
                f"ALTER TABLE {quote(User._meta.db_table)} DROP COLUMN machine_user_id"
            )


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0008_move_staffattendance_model"),
        ("staff", "0005_remove_staffattendance_model_state"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="StaffScannerIdentity",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("machine_user_id", models.CharField(db_index=True, max_length=50, unique=True)),
                (
                    "user",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="scanner_identity",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
        ),
        migrations.RunPython(copy_existing_scanner_ids, migrations.RunPython.noop),
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunPython(drop_old_user_scanner_column, migrations.RunPython.noop),
            ],
            state_operations=[
                migrations.RemoveField(model_name="user", name="machine_user_id"),
            ],
        ),
    ]
