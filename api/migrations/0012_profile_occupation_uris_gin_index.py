from django.contrib.postgres.indexes import GinIndex
from django.db import migrations


class Migration(migrations.Migration):
    atomic = False

    dependencies = [
        ("api", "0011_nace_sectors"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunSQL(
                    sql=(
                        'CREATE INDEX CONCURRENTLY IF NOT EXISTS '
                        '"profile_occupation_uris_gin" '
                        'ON "api_profile" USING gin ("occupation_uris");'
                    ),
                    reverse_sql=(
                        'DROP INDEX CONCURRENTLY IF EXISTS '
                        '"profile_occupation_uris_gin";'
                    ),
                )
            ],
            state_operations=[
                migrations.AddIndex(
                    model_name="profile",
                    index=GinIndex(
                        fields=["occupation_uris"],
                        name="profile_occupation_uris_gin",
                    ),
                )
            ],
        )
    ]
