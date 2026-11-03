from django.db import migrations, models


def populate_categories(apps, schema_editor):
    Destination = apps.get_model('itineraries', 'Destination')
    database = schema_editor.connection.alias
    for destination in Destination.objects.using(database).all().iterator():
        destination.categories = [destination.category] if destination.category and destination.category != 'Beach & coastal' else []
        destination.save(using=database, update_fields=['categories'])


class Migration(migrations.Migration):
    dependencies = [('itineraries', '0012_stored_media')]

    operations = [
        migrations.AddField(
            model_name='destination',
            name='categories',
            field=models.JSONField(blank=True, default=list),
        ),
        migrations.RunPython(populate_categories, migrations.RunPython.noop),
    ]
