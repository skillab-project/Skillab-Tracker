from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("api", "0013_course_europass_fields"),
    ]

    operations = [
        migrations.AddField(
            model_name="lawpolicy",
            name="eurovoc_descriptors",
            field=models.JSONField(
                blank=True,
                help_text="EuroVoc descriptors from EUR-Lex metadata.",
                null=True,
            ),
        ),
    ]
