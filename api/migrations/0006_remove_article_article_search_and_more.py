import django.contrib.postgres.indexes
import django.contrib.postgres.search
import pgtrigger.compiler
import pgtrigger.migrations
from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('api', '0005_alter_course_rating'),
    ]

    operations = [
        migrations.RemoveIndex(
            model_name='article',
            name='article_search',
        ),
        migrations.RemoveIndex(
            model_name='course',
            name='course_search',
        ),
        migrations.RemoveIndex(
            model_name='job',
            name='job_search',
        ),
        migrations.RemoveIndex(
            model_name='lawpolicy',
            name='law_policy_search',
        ),
        migrations.RemoveIndex(
            model_name='lawpublication',
            name='law_publication_search',
        ),
        migrations.RemoveIndex(
            model_name='organization',
            name='organization_search',
        ),
        migrations.RemoveIndex(
            model_name='profile',
            name='profile_search',
        ),
        migrations.RemoveIndex(
            model_name='project',
            name='project_search',
        ),
        migrations.AddField(
            model_name='article',
            name='search_vector',
            field=django.contrib.postgres.search.SearchVectorField(null=True),
        ),
        migrations.AddField(
            model_name='course',
            name='search_vector',
            field=django.contrib.postgres.search.SearchVectorField(null=True),
        ),
        migrations.AddField(
            model_name='job',
            name='search_vector',
            field=django.contrib.postgres.search.SearchVectorField(null=True),
        ),
        migrations.AddField(
            model_name='lawpolicy',
            name='search_vector',
            field=django.contrib.postgres.search.SearchVectorField(null=True),
        ),
        migrations.AddField(
            model_name='lawpublication',
            name='search_vector',
            field=django.contrib.postgres.search.SearchVectorField(null=True),
        ),
        migrations.AddField(
            model_name='organization',
            name='search_vector',
            field=django.contrib.postgres.search.SearchVectorField(null=True),
        ),
        migrations.AddField(
            model_name='profile',
            name='search_vector',
            field=django.contrib.postgres.search.SearchVectorField(null=True),
        ),
        migrations.AddField(
            model_name='project',
            name='search_vector',
            field=django.contrib.postgres.search.SearchVectorField(null=True),
        ),
        migrations.AddIndex(
            model_name='article',
            index=django.contrib.postgres.indexes.GinIndex(fields=['search_vector'], name='api_article_search__e31a27_gin'),
        ),
        migrations.AddIndex(
            model_name='course',
            index=django.contrib.postgres.indexes.GinIndex(fields=['search_vector'], name='api_course_search__338630_gin'),
        ),
        migrations.AddIndex(
            model_name='job',
            index=django.contrib.postgres.indexes.GinIndex(fields=['search_vector'], name='api_job_search__28b2a1_gin'),
        ),
        migrations.AddIndex(
            model_name='lawpolicy',
            index=django.contrib.postgres.indexes.GinIndex(fields=['search_vector'], name='api_lawpoli_search__02d935_gin'),
        ),
        migrations.AddIndex(
            model_name='lawpublication',
            index=django.contrib.postgres.indexes.GinIndex(fields=['search_vector'], name='api_lawpubl_search__f14125_gin'),
        ),
        migrations.AddIndex(
            model_name='organization',
            index=django.contrib.postgres.indexes.GinIndex(fields=['search_vector'], name='api_organiz_search__78fd14_gin'),
        ),
        migrations.AddIndex(
            model_name='profile',
            index=django.contrib.postgres.indexes.GinIndex(fields=['search_vector'], name='api_profile_search__cd525a_gin'),
        ),
        migrations.AddIndex(
            model_name='project',
            index=django.contrib.postgres.indexes.GinIndex(fields=['search_vector'], name='api_project_search__e7a039_gin'),
        ),
        pgtrigger.migrations.AddTrigger(
            model_name='article',
            trigger=pgtrigger.compiler.Trigger(name='article_search_vector', sql=pgtrigger.compiler.UpsertTriggerSql(execute='tsvector_update_trigger("search_vector", "pg_catalog.english", "title", "summary", "doi", "authors")', func='', hash='aa2138d3ad8a1ce08f1268de416fdb95a0f9afef', operation='INSERT OR UPDATE OF "title", "summary", "doi", "authors"', pgid='pgtrigger_article_search_vector_1654c', table='api_article', when='BEFORE')),
        ),
        pgtrigger.migrations.AddTrigger(
            model_name='course',
            trigger=pgtrigger.compiler.Trigger(name='course_search_vector', sql=pgtrigger.compiler.UpsertTriggerSql(execute='tsvector_update_trigger("search_vector", "pg_catalog.english", "title", "description")', func='', hash='d2419259b224ef1c1dab7d7e010e3e0cf29e87a2', operation='INSERT OR UPDATE OF "title", "description"', pgid='pgtrigger_course_search_vector_a8ca9', table='api_course', when='BEFORE')),
        ),
        pgtrigger.migrations.AddTrigger(
            model_name='job',
            trigger=pgtrigger.compiler.Trigger(name='job_search_vector', sql=pgtrigger.compiler.UpsertTriggerSql(execute='tsvector_update_trigger("search_vector", "pg_catalog.english", "title", "description", "location", "type", "experience_level")', func='', hash='c5fdd6a74d57e77232456076ab2a41a948bd3f4c', operation='INSERT OR UPDATE OF "title", "description", "location", "type", "experience_level"', pgid='pgtrigger_job_search_vector_a985e', table='api_job', when='BEFORE')),
        ),
        pgtrigger.migrations.AddTrigger(
            model_name='lawpolicy',
            trigger=pgtrigger.compiler.Trigger(name='law_policy_search_vector', sql=pgtrigger.compiler.UpsertTriggerSql(execute='tsvector_update_trigger("search_vector", "pg_catalog.english", "title", "summary", "authors", "type")', func='', hash='7f8524dae2f509aeaf4dca977193dba84a254051', operation='INSERT OR UPDATE OF "title", "summary", "authors", "type"', pgid='pgtrigger_law_policy_search_vector_43d4e', table='api_lawpolicy', when='BEFORE')),
        ),
        pgtrigger.migrations.AddTrigger(
            model_name='lawpublication',
            trigger=pgtrigger.compiler.Trigger(name='law_publication_search_vector', sql=pgtrigger.compiler.UpsertTriggerSql(execute='tsvector_update_trigger("search_vector", "pg_catalog.english", "title", "summary", "authors", "isbn")', func='', hash='db6633aa0da9d880ca1e32cf5c1233d40b337622', operation='INSERT OR UPDATE OF "title", "summary", "authors", "isbn"', pgid='pgtrigger_law_publication_search_vector_44de4', table='api_lawpublication', when='BEFORE')),
        ),
        pgtrigger.migrations.AddTrigger(
            model_name='organization',
            trigger=pgtrigger.compiler.Trigger(name='organization_search_vector', sql=pgtrigger.compiler.UpsertTriggerSql(execute='tsvector_update_trigger("search_vector", "pg_catalog.english", "name", "description", "country", "city", "postcode", "street")', func='', hash='e0976019933da2924bc00a7be7d1ee00a3ac6622', operation='INSERT OR UPDATE OF "name", "description", "country", "city", "postcode", "street"', pgid='pgtrigger_organization_search_vector_dd814', table='api_organization', when='BEFORE')),
        ),
        pgtrigger.migrations.AddTrigger(
            model_name='profile',
            trigger=pgtrigger.compiler.Trigger(name='profile_search_vector', sql=pgtrigger.compiler.UpsertTriggerSql(execute='tsvector_update_trigger("search_vector", "pg_catalog.english", "full_name", "location", "content", "occupation")', func='', hash='5687f52f004bcfa0162d96ec42b250c497cc6c77', operation='INSERT OR UPDATE OF "full_name", "location", "content", "occupation"', pgid='pgtrigger_profile_search_vector_4697d', table='api_profile', when='BEFORE')),
        ),
        pgtrigger.migrations.AddTrigger(
            model_name='project',
            trigger=pgtrigger.compiler.Trigger(name='project_search_vector', sql=pgtrigger.compiler.UpsertTriggerSql(execute='tsvector_update_trigger("search_vector", "pg_catalog.english", "title", "objective")', func='', hash='2db1028c35bb17aa2c939df42784f6709f26410a', operation='INSERT OR UPDATE OF "title", "objective"', pgid='pgtrigger_project_search_vector_3b5b6', table='api_project', when='BEFORE')),
        ),
    ]
