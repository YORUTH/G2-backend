from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0008_move_staffattendance_model"),
        ("staff", "0004_staffattendance"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[],
            state_operations=[migrations.DeleteModel(name="StaffAttendance")],
        ),
    ]
