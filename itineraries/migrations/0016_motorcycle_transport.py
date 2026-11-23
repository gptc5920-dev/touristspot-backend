from django.db import migrations, models


def update_destination_transport(apps, schema_editor):
    Destination = apps.get_model('itineraries', 'Destination')
    for destination in Destination.objects.using(schema_editor.connection.alias).all().iterator():
        options = destination.transportation_options or []
        destination.transportation_options = ['Motorcycle'] if any(
            isinstance(option, str) and option.strip().casefold() in {'motorcycle', 'motorcycle taxi'}
            for option in options
        ) else []
        destination.save(using=schema_editor.connection.alias, update_fields=['transportation_options'])


class Migration(migrations.Migration):
    dependencies = [('itineraries', '0015_update_destination_categories')]
    operations = [
        migrations.RunPython(update_destination_transport, migrations.RunPython.noop),
        migrations.AlterField(
            model_name='touristprofile', name='preferred_transportation',
            field=models.CharField(choices=[('public', 'Public transit'), ('motorcycle', 'Motorcycle'), ('private', 'Private vehicle'), ('walking', 'Walking')], default='public', max_length=20),
        ),
    ]
