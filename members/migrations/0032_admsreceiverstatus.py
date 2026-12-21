from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("members", "0031_memberprofile_face_enrolled_at_and_more"),
    ]

    operations = [
        migrations.CreateModel(
            name="ADMSReceiverStatus",
            fields=[
                (
                    "key",
                    models.CharField(default="default", max_length=32, primary_key=True, serialize=False),
                ),
                ("payload", models.JSONField(default=dict)),
                ("received_at", models.DateTimeField(auto_now=True)),
            ],
            options={
                "verbose_name": "ADMS receiver status",
                "verbose_name_plural": "ADMS receiver status",
            },
        ),
    ]
