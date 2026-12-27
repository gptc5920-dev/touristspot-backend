"""Validated business offerings and estimated group costs, in Philippine pesos."""

from decimal import Decimal, InvalidOperation
from math import ceil

from django.core.exceptions import ValidationError


MUNICIPALITY_CODE = '0907214000'
TRANSPORT_OPTIONS = {'Public transit', 'Motorcycle', 'Private vehicle', 'Walking'}
OFFERING_KINDS = {'food', 'service', 'room', 'camping', 'transport'}
OFFERING_UNITS = {'per_person', 'per_group', 'per_room', 'per_vehicle'}


def local_destinations(queryset):
    return queryset.filter(municipality_code=MUNICIPALITY_CODE)


def normalize_offerings(values):
    if not isinstance(values, list) or len(values) > 100:
        raise ValidationError('Provide a list of at most 100 business offerings.')
    result = []
    seen = set()
    for index, item in enumerate(values, 1):
        try:
            if not isinstance(item, dict):
                raise ValueError('Each offering must be an object.')
            name = item.get('name', '')
            if not isinstance(name, str) or not 1 <= len(name.strip()) <= 120:
                raise ValueError('Enter an offering name of 1 to 120 characters.')
            kind, unit = item.get('kind'), item.get('unit')
            if kind not in OFFERING_KINDS or unit not in OFFERING_UNITS:
                raise ValueError('Choose a supported offering type and price unit.')
            prices = []
            for field in ('price_min', 'price_max'):
                raw = item.get(field)
                if raw in (None, '') or isinstance(raw, bool):
                    raise ValueError('Enter both minimum and maximum prices; use 0 for free services.')
                value = Decimal(str(raw))
                if not value.is_finite() or not 0 <= value <= Decimal('99999999.99') or value.as_tuple().exponent < -2:
                    raise ValueError('Prices must be nonnegative amounts with at most two decimal places.')
                prices.append(value)
            if prices[0] > prices[1]:
                raise ValueError('Maximum price must be at least the minimum price.')
            normalized = {'name': name.strip(), 'kind': kind, 'unit': unit,
                          'price_min': str(prices[0]), 'price_max': str(prices[1])}
            identity = (kind, normalized['name'].casefold())
            if identity in seen:
                raise ValueError('Offering names must be unique within each type.')
            seen.add(identity)
            if unit in {'per_room', 'per_vehicle'} or kind in {'room', 'camping'}:
                for field in ('capacity', 'available_units'):
                    raw = item.get(field)
                    if isinstance(raw, bool) or not str(raw).isdigit() or len(str(raw)) > 4 or not 1 <= int(raw) <= 1000:
                        raise ValueError('Capacity and available units must be whole numbers from 1 to 1000.')
                    normalized[field] = int(raw)
            if kind in {'room', 'camping'}:
                if unit not in {'per_room', 'per_person', 'per_group'}:
                    raise ValueError('Accommodation prices must be per room/tent, person, or group per night.')
                for field, default in [('check_in', '14:00'), ('check_out', '11:00')]:
                    value = item.get(field) or default
                    from datetime import datetime
                    datetime.strptime(value, '%H:%M')
                    normalized[field] = value
            result.append(normalized)
        except (ValueError, TypeError, InvalidOperation) as error:
            raise ValidationError(f'Offering {index}: {error}') from error
    return result


def offering_cost(offering, travelers, quantity=1):
    unit = offering['unit']
    units = travelers if unit == 'per_person' else ceil(travelers / offering['capacity']) if unit in {'per_room', 'per_vehicle'} else 1
    if 'available_units' in offering:
        # Room/tent inventories describe capacity even when a rate is per guest.
        required = ceil(travelers / offering['capacity'])
        if required > offering['available_units']:
            return None
    return tuple(Decimal(offering[field]) * units * quantity for field in ('price_min', 'price_max'))


def lowest_offering(destinations, kind, travelers):
    choices = []
    for destination in destinations:
        for offering in destination.offerings:
            if offering['kind'] != kind:
                continue
            cost = offering_cost(offering, travelers)
            if cost is not None:
                choices.append((cost[1], destination.name, offering['name'], destination, offering, cost))
    return min(choices, key=lambda item: item[:3])[3:] if choices else None


def estimated_visit_cost(destination, travelers=1):
    """Entrance plus one meal when sold; services remain explicitly optional."""
    entrance = destination.entrance_fee * travelers
    meal = lowest_offering([destination], 'food', travelers)
    return (entrance + (meal[2][0] if meal else 0), entrance + (meal[2][1] if meal else 0))


def matches_preferences(destination, interests, categories, maximum_budget, activities=()):
    from .activities import matching_activities
    def normalized(values):
        return {str(value).strip().casefold() for value in values}
    relevant = bool(normalized(interests) & normalized(destination.interests)
                    or normalized(categories) & normalized(destination.category_values))
    return relevant and (not activities or bool(matching_activities(destination, activities))) and (maximum_budget is None or estimated_visit_cost(destination)[1] <= maximum_budget)
