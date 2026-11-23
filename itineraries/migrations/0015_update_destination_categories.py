from django.db import migrations


def convert_categories(values):
    replacements = {
        'Food & Accommodation': ['Food', 'Accommodation'],
        'Food & dining': ['Food'],
        'Cultural heritage': [],
        'Park & family attraction': [],
        'Beach & coastal': [],
    }
    return list(dict.fromkeys(item for value in values for item in replacements.get(value, [value])))


def update_categories(apps, schema_editor):
    Destination = apps.get_model('itineraries', 'Destination')
    TouristProfile = apps.get_model('itineraries', 'TouristProfile')
    alias = schema_editor.connection.alias
    for destination in Destination.objects.using(alias).all().iterator():
        values = convert_categories(destination.categories or [destination.category])
        destination.categories = values
        # Retain the legacy value when no category remains, so staff can recategorize it.
        if values:
            destination.category = values[0]
        destination.save(using=alias, update_fields=['category', 'categories'])
    for profile in TouristProfile.objects.using(alias).all().iterator():
        profile.preferred_categories = convert_categories(profile.preferred_categories or [])
        profile.save(using=alias, update_fields=['preferred_categories'])


class Migration(migrations.Migration):
    dependencies = [('itineraries', '0014_destinationphoto')]
    operations = [migrations.RunPython(update_categories, migrations.RunPython.noop)]
