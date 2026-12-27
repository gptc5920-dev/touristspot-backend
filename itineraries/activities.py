"""Activity preferences matched against the office's actual destination records."""

import re

from django.core.exceptions import ValidationError


ACTIVITY_CHOICES = ('Hiking', 'Walking', 'Guided tour', 'Camping', 'Swimming',
                    'Photography', 'Local dining', 'Sightseeing', 'Bird watching')
ACTIVITY_ALIASES = {
    'hiking': {'hiking', 'hike', 'guided hike', 'trekking'},
    'walking': {'walking', 'nature walk', 'garden walk', 'heritage walk'},
    'guided tour': {'guided tour', 'guided hike', 'guided hiking tour', 'heritage tour', 'museum tour', 'walking tour'},
    'local dining': {'local dining', 'dining', 'food tasting'},
    'camping': {'camping', 'tent camping', 'tent accommodation'},
}


def validate_activities(values):
    if not isinstance(values, list) or len(values) > len(ACTIVITY_CHOICES) or any(not isinstance(item, str) or item not in ACTIVITY_CHOICES for item in values):
        raise ValidationError('Choose activities from the available list.')
    if len(set(values)) != len(values):
        raise ValidationError('Choose each activity only once.')
    return values


def matching_activities(destination, requested):
    available = {str(value).strip().casefold() for value in destination.activities}
    # Service names such as "Guided hiking tour" are also business-supplied
    # evidence; descriptions alone are not proof that an activity is offered.
    service_names = [str(item['name']).casefold() for item in destination.offerings if item['kind'] == 'service']
    matches = []
    for activity in requested:
        aliases = ACTIVITY_ALIASES.get(activity.casefold(), {activity.casefold()})
        if available & aliases or any(re.search(r'\b' + re.escape(alias) + r'\b', name) for alias in aliases for name in service_names):
            matches.append(activity)
        elif activity == 'Camping' and any(item['kind'] == 'camping' for item in destination.offerings):
            matches.append(activity)
    return matches
