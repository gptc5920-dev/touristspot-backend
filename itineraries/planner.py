"""Deterministic, dated trip schedules and transparent estimated cost ranges."""

from datetime import date, datetime, timedelta
from decimal import Decimal
from math import ceil

from django.db.models import Avg, Count

from .business import local_destinations, lowest_offering, offering_cost
from .models import Destination
from .recommender import HybridRecommendationEngine, distance_kilometers, estimated_travel_minutes
from .activities import matching_activities


ZERO = Decimal('0')


def build_schedule(data, user=None):
    from .views import destination_payload, destination_unavailability_reason, format_clock

    trip_date = date.fromisoformat(data['travel_date'])
    day_count, travelers = int(data.get('travel_days', 1)), int(data.get('travelers') or 1)
    transport, pace = data['transportation'], data['pace']
    nights = day_count - 1
    limit = Decimal(str(data['budget'])) if data.get('budget') not in (None, '') else None
    records = list(local_destinations(Destination.objects.filter(is_active=True, is_verified=True))
        .exclude(id__in=data.get('excluded_destinations', [])).prefetch_related('supporting_photos')
        .annotate(average_rating=Avg('reviews__rating'), review_count=Count('reviews')))
    if not records:
        return None
    engine = HybridRecommendationEngine(data, user=user)
    activities = data.get('activities', [])
    selected_ids = set(data.get('preferred_destinations', []))
    sightseeing = [item for item in records if not activities or matching_activities(item, activities) or item.id in selected_ids]
    ranked = engine.rank(sightseeing)
    included, adjustments, days, all_stops, cost_items = set(), [], [], [], []
    totals = {key: [ZERO, ZERO] for key in ('entrance_fees', 'transportation', 'food_and_drinks', 'accommodation', 'services')}
    missing = set()
    selected_services = {(item['destination_id'], item['name']) for item in data.get('selected_services', [])}
    applied_services = set()
    route_distance = 0.0
    missing_distance = False
    origin = None
    if data.get('latitude') not in (None, ''):
        from types import SimpleNamespace
        origin = SimpleNamespace(latitude=data['latitude'], longitude=data['longitude'], name=data['starting_location'])
    accommodation = None
    lodging_cost = (ZERO, ZERO)
    if nights:
        choices = [item for item in records if all(not destination_unavailability_reason(item, trip_date + timedelta(days=i)) for i in range(nights))]
        if data.get('accommodation_destination'):
            choices = [item for item in choices if item.id == int(data['accommodation_destination'])]
        accommodation = lowest_offering(choices, data.get('accommodation_type', 'room'), travelers)
        if accommodation is None:
            return {'error': 'No listed accommodation fits the group and overnight dates. Add room or camping rates and capacity, or choose another stay type.'}
        lodging_cost = tuple(value * nights for value in accommodation[2])

    def record_cost(category, label, cost, **extra):
        if cost is None:
            missing.add(category)
            return
        for index in range(2):
            totals[category][index] += cost[index]
        cost_items.append({'category': category, 'label': label, 'min': float(cost[0]), 'max': float(cost[1]), **extra})

    if accommodation:
        place, offering, _ = accommodation
        record_cost('accommodation', f"{place.name}: {offering['name']} ({nights} night(s))", lodging_cost,
                    destination_id=place.id, rooms_required=ceil(travelers / offering['capacity']),
                    capacity=offering['capacity'], available_units=offering['available_units'])

    def travel_leg(previous, destination, cursor, day_date, kind='travel'):
        distance = distance_kilometers(previous.latitude, previous.longitude, destination) if previous else None
        minutes = estimated_travel_minutes(distance, transport)
        if minutes is None:
            minutes = 50 if transport == 'walking' else 25
        arrival = cursor + timedelta(minutes=minutes)
        return arrival, {'type': kind, 'title': f'Travel to {destination.name}',
            'date': day_date.isoformat(), 'start': format_clock(cursor), 'end': format_clock(arrival),
            'duration_minutes': minutes, 'transportation': transport,
            'distance_km': round(distance, 2) if distance is not None else None,
            'description': 'Approximate distance and mode-based estimate; excludes live traffic and road detours.' if distance is not None else 'Approximate transfer time; choose a starting map pin for a distance-based estimate.'}

    for day_index in range(day_count):
        day_date = trip_date + timedelta(days=day_index)
        start = datetime.combine(day_date, datetime.strptime(data['start_time'], '%H:%M').time())
        end = datetime.combine(day_date, datetime.strptime(data['end_time'], '%H:%M').time())
        previous = accommodation[0] if accommodation and day_index else origin
        cursor, stops, day_places = start, [], []
        lunch_added = False
        if accommodation and day_index:
            # Check-out may happen before sightseeing; subsequent nights keep
            # the room so the traveler does not repeatedly check in and out.
            if day_index == day_count - 1:
                checkout = datetime.combine(day_date, datetime.strptime(accommodation[1]['check_out'], '%H:%M').time())
                checkout_at = min(start, checkout)
                stops.append({'type': 'checkout', 'title': f'Check out: {accommodation[0].name}',
                    'date': day_date.isoformat(), 'start': format_clock(checkout_at), 'end': format_clock(checkout_at),
                    'duration_minutes': 0, 'description': f"Check out by {accommodation[1]['check_out']}. Confirm with the business."})
        for recommendation in ranked:
            destination = recommendation.destination
            if destination.id in included or destination_unavailability_reason(destination, day_date):
                continue
            arrival, transfer = travel_leg(previous, destination, cursor, day_date)
            transfer_distance = transfer['distance_km']
            opens, closes = datetime.combine(day_date, destination.opening_time), datetime.combine(day_date, destination.closing_time)
            arrival = max(arrival, opens)
            duration = round(destination.visit_minutes * {'relaxed': 1.2, 'balanced': 1, 'fast': 0.8}[pace])
            lunch_minutes = 50 if not lunch_added and arrival.hour >= 11 else 0
            departure = arrival + timedelta(minutes=duration + lunch_minutes)
            target = accommodation[0] if accommodation and day_index < nights else origin
            return_distance = distance_kilometers(destination.latitude, destination.longitude, target) if target else None
            return_minutes = estimated_travel_minutes(return_distance, transport) or (50 if transport == 'walking' else 25)
            if departure > closes or departure + timedelta(minutes=return_minutes) > end:
                continue
            fee = destination.entrance_fee * travelers
            services = [(offer, offering_cost(offer, travelers)) for offer in destination.offerings
                        if offer['kind'] == 'service' and (destination.id, offer['name']) in selected_services]
            added_cost = fee + sum((cost[1] for _, cost in services if cost), ZERO)
            # Budget comparisons reserve accommodation; food/transport are
            # included in the final estimate and explicitly checked below.
            if limit is not None and sum((value[1] for value in totals.values()), ZERO) + added_cost > limit:
                continue
            stops.append(transfer)
            if transfer_distance is not None:
                route_distance += distance_kilometers(previous.latitude, previous.longitude, destination)
            else:
                missing_distance = True
            if arrival > cursor + timedelta(minutes=transfer['duration_minutes']):
                wait_start = cursor + timedelta(minutes=transfer['duration_minutes'])
                stops.append({'type': 'wait', 'title': 'Wait for opening', 'date': day_date.isoformat(),
                    'start': format_clock(wait_start), 'end': format_clock(arrival),
                    'duration_minutes': int((arrival - wait_start).total_seconds() // 60), 'description': 'Destination opens after your estimated arrival.'})
            if lunch_minutes:
                lunch_end = arrival + timedelta(minutes=lunch_minutes)
                stops.append({'type': 'meal', 'title': 'Meal break', 'date': day_date.isoformat(),
                    'start': format_clock(arrival), 'end': format_clock(lunch_end), 'duration_minutes': lunch_minutes,
                    'description': 'Time set aside for a meal. Listed meal ranges are included in the daily budget when available.'})
                arrival = lunch_end
                lunch_added = True
            stops.append({'type': 'destination', 'id': destination.id, 'title': destination.name,
                'date': day_date.isoformat(), 'arrival_at': arrival.isoformat(), 'departure_at': departure.isoformat(),
                'start': format_clock(arrival), 'end': format_clock(departure), 'duration_minutes': duration,
                'description': destination.description, 'address': destination.address,
                'image_url': destination_payload(destination)['image_url'], 'activities': destination.activities,
                'offerings': destination.offerings, 'accessibility': destination.accessibility,
                'estimated_cost': float(destination.entrance_fee), 'group_entrance_fee': float(fee),
                'average_rating': round(float(destination.average_rating), 1) if destination.average_rating is not None else None,
                'review_count': destination.review_count, 'safety_reminders': destination.safety_reminders,
                'coordinates': [float(destination.latitude), float(destination.longitude)], 'recommendation': recommendation.payload()})
            record_cost('entrance_fees', destination.name, (fee, fee), destination_id=destination.id)
            for offering, cost in services:
                record_cost('services', f"{destination.name}: {offering['name']}", cost)
                applied_services.add((destination.id, offering['name']))
            included.add(destination.id)
            day_places.append(destination)
            cursor, previous = departure, destination
            if len(day_places) >= {'relaxed': 2, 'balanced': 3, 'fast': 4}[pace]:
                break
        if not day_places:
            adjustments.append(f'{day_date.isoformat()}: no additional destinations fit; time is left free.')
        if previous and (day_places or accommodation):
            target = accommodation[0] if accommodation and day_index < nights else origin
            if target:
                arrival, leg = travel_leg(previous, target, cursor, day_date, 'travel' if day_index < nights else 'return')
                route_distance += distance_kilometers(previous.latitude, previous.longitude, target)
            else:
                minutes = 50 if transport == 'walking' else 25
                arrival = cursor + timedelta(minutes=minutes)
                leg = {'type': 'return', 'title': 'Return to starting location', 'date': day_date.isoformat(),
                    'start': format_clock(cursor), 'end': format_clock(arrival), 'duration_minutes': minutes,
                    'transportation': transport, 'description': 'Approximate return transfer; starting coordinates unavailable.'}
                missing_distance = True
            if arrival > end:
                return {'error': 'The overnight transfer does not fit the selected daily hours. Extend the hours or choose a closer accommodation.'}
            stops.append(leg)
            if accommodation and day_index < nights:
                checkin = max(arrival, datetime.combine(day_date, datetime.strptime(accommodation[1]['check_in'], '%H:%M').time()))
                if day_index == 0 and checkin > end:
                    return {'error': 'Accommodation check-in is after the selected day ends. Extend the daily hours.'}
                stops.append({'type': 'accommodation', 'title': f"{'Check in' if day_index == 0 else 'Overnight stay'}: {accommodation[0].name}",
                    'date': day_date.isoformat(), 'start': format_clock(checkin if day_index == 0 else arrival),
                    'end': format_clock(checkin if day_index == 0 else arrival), 'duration_minutes': 0,
                    'description': f"{accommodation[1]['name']}; {travelers} guest(s), {ceil(travelers / accommodation[1]['capacity'])} room(s)/tent(s). Check-out by {accommodation[1]['check_out']} on {(trip_date + timedelta(days=nights)).isoformat()}.",
                    'check_in_at': checkin.isoformat() if day_index == 0 else None,
                    'check_out_at': datetime.combine(trip_date + timedelta(days=nights), datetime.strptime(accommodation[1]['check_out'], '%H:%M').time()).isoformat()})
        meal = lowest_offering([*day_places, *([accommodation[0]] if accommodation else [])], 'food', travelers)
        if meal:
            meals = int(data.get('meals_per_day', 3))
            record_cost('food_and_drinks', f"{day_date}: {meal[0].name} — {meals} meal(s) per traveler", tuple(value * meals for value in meal[2]))
        else:
            missing.add('food_and_drinks')
        if transport == 'public' and data.get('transport_budget_per_day') in (None, ''):
            fare = lowest_offering([*day_places, *([accommodation[0]] if accommodation else [])], 'transport', travelers)
            if fare:
                legs = sum(stop['type'] in {'travel', 'return'} for stop in stops)
                record_cost('transportation', f"{day_date}: {fare[0].name}, {legs} estimated transfer(s)", tuple(value * legs for value in fare[2]))
            else:
                missing.add('transportation')
        days.append({'label': f'Day {day_index + 1}', 'date': day_date.isoformat(), 'stops': stops,
            'origin': {'label': accommodation[0].name, 'latitude': float(accommodation[0].latitude), 'longitude': float(accommodation[0].longitude)} if accommodation and day_index else
                      {'label': data['starting_location'], 'latitude': data.get('latitude', ''), 'longitude': data.get('longitude', '')}})
        all_stops.extend(stops)

    if not included:
        return {'error': 'No destination fits the selected dates, hours, and estimated budget. Adjust your trip preferences.'}
    if transport == 'walking':
        record_cost('transportation', 'Walking', (ZERO, ZERO))
    elif transport in {'private', 'motorcycle'} and data.get('fuel_price_per_liter') not in (None, '') and data.get('fuel_efficiency_km_per_liter') not in (None, '') and not missing_distance:
        fuel = Decimal(str(route_distance)) / Decimal(str(data['fuel_efficiency_km_per_liter'])) * Decimal(str(data['fuel_price_per_liter'])) * int(data.get('vehicles', 1))
        record_cost('transportation', f'Estimated fuel for {route_distance:.1f} km straight-line distance; road distance may be longer', (fuel, fuel))
    elif transport == 'public':
        if data.get('transport_budget_per_day') not in (None, ''):
            fare = Decimal(str(data['transport_budget_per_day'])) * day_count
            record_cost('transportation', 'Traveler-provided daily transport allowance for the group', (fare, fare))
    else:
        missing.add('transportation')
    if selected_services - applied_services:
        adjustments.append('Some selected services could not be included because their destination was not scheduled or capacity was insufficient.')
    if activities and not any(matching_activities(item, activities) for item in records if item.id in included):
        adjustments.append('Your explicitly selected places do not list the requested activities. Confirm activities with the business before traveling.')
    if set(data.get('preferred_destinations', [])) - included:
        adjustments.append('Some preferred destinations did not fit the dates, hours, or estimated budget.')
    minimum, maximum = (sum((value[index] for value in totals.values()), ZERO) for index in range(2))
    if limit is not None and maximum > limit:
        return {'error': f'The estimated trip maximum (PHP {maximum:.2f}) exceeds your group budget (PHP {limit:.2f}). Reduce days or services, choose a cheaper stay, or increase the budget.'}
    if missing:
        adjustments.append('The budget is incomplete: add prices for ' + ', '.join(sorted(missing)).replace('_', ' ') + '. Unlisted costs are not treated as free.')
    return {'title': f'{trip_date.isoformat()} {day_count}-day {pace} trip', 'day': {key: days[0][key] for key in ('label', 'date')},
        'days': days, 'stops': all_stops, 'adjustments': adjustments,
        'alternatives': [{**destination_payload(item.destination), 'recommendation': item.payload()} for item in ranked if item.destination.id not in included][:3],
        'map': [stop for stop in all_stops if stop['type'] == 'destination'],
        'budget': {**{key: float(value[1]) if key not in missing else None for key, value in totals.items()},
            'total': float(maximum.quantize(Decimal('.01'))), 'total_min': float(minimum.quantize(Decimal('.01'))),
            'total_max': float(maximum.quantize(Decimal('.01'))), 'complete': not missing, 'missing_categories': sorted(missing), 'items': cost_items,
            'notice': 'Estimated prices for the whole group, not a booking or quotation. Food uses listed meal ranges at scheduled businesses; optional services are charged only when selected. Fuel uses straight-line distance, not road distance. Missing costs are excluded from the subtotal.'},
        'summary': {'destinations': len(included), 'travel_days': day_count, 'nights': nights, 'travelers': travelers,
            'adults': int(data.get('adults', travelers)), 'children': int(data.get('children', 0)), 'seniors': int(data.get('seniors', 0)),
            'travel_minutes': sum(stop['duration_minutes'] for stop in all_stops if stop['type'] in {'travel', 'return'}),
            'pace': pace, 'recommendation_engine': engine.metadata()}}
