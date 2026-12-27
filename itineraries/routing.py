"""On-demand, cached road routes to verified destination records."""

import hashlib
import json
import math
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from django.conf import settings
from django.core.cache import cache
from django.http import JsonResponse
from django.views.decorators.http import require_POST

from .models import Destination
from .business import local_destinations


class RouteError(Exception):
    def __init__(self, message, status=503):
        self.message, self.status = message, status


def position(latitude, longitude):
    if any(isinstance(value, bool) or value in (None, '') for value in (latitude, longitude)):
        raise ValueError('Both coordinates are required.')
    latitude, longitude = float(latitude), float(longitude)
    if not math.isfinite(latitude) or not math.isfinite(longitude) or not -90 <= latitude <= 90 or not -180 <= longitude <= 180:
        raise ValueError('Coordinates are out of range.')
    return [latitude, longitude]


def fetch_json(url):
    request = Request(url, headers={'Accept': 'application/json', 'User-Agent': settings.TRAVEL_MAP_USER_AGENT})
    with urlopen(request, timeout=12) as response:
        raw = response.read(2_000_001)
    if len(raw) > 2_000_000:
        raise ValueError('Map response exceeds size limit.')
    return json.loads(raw)


def starting_point(data):
    label = data.get('starting_location', '')
    if not isinstance(label, str) or not label.strip() or len(label) > 255:
        raise RouteError('Enter a starting location or choose a starting pin on the map.', 400)
    label = label.strip()
    latitude, longitude = data.get('latitude'), data.get('longitude')
    if latitude not in (None, '') or longitude not in (None, ''):
        try:
            return {'label': label, 'coordinates': position(latitude, longitude)}
        except (TypeError, ValueError, OverflowError):
            raise RouteError('Choose a valid starting pin with both latitude and longitude.', 400)
    # Coordinate-only starting locations also work without a geocoder request.
    parts = label.split(',')
    if len(parts) == 2:
        try:
            return {'label': label, 'coordinates': position(*parts)}
        except (TypeError, ValueError, OverflowError):
            pass
    key = 'route-origin:' + hashlib.sha256(label.casefold().encode()).hexdigest()
    origin = cache.get(key)
    if origin is not None:
        return origin
    if not cache.add('route-geocoder-rate', True, timeout=1):
        raise RouteError('Location search is busy. Please retry in a moment.')
    query = urlencode({'q': label, 'format': 'jsonv2', 'limit': 1, 'countrycodes': 'ph',
                       'viewbox': '122.9,8.9,124.1,7.7', 'bounded': 0})
    rows = fetch_json(f'{settings.TRAVEL_GEOCODING_URL}?{query}')
    if not isinstance(rows, list) or not rows or not isinstance(rows[0], dict):
        raise RouteError('Starting location was not found. Choose a pin on the map for an exact route.', 422)
    origin = {'label': str(rows[0].get('display_name') or label)[:255],
              'coordinates': position(rows[0].get('lat'), rows[0].get('lon'))}
    cache.set(key, origin, timeout=86400)
    return origin


def road_routes(points, walking, stop_names):
    coordinates = ';'.join(f'{longitude:.6f},{latitude:.6f}' for latitude, longitude in points)
    base = settings.TRAVEL_WALKING_ROUTE_URL if walking else settings.TRAVEL_DRIVING_ROUTE_URL
    key = 'road-route:' + hashlib.sha256(f'{base}:{coordinates}'.encode()).hexdigest()
    cached = cache.get(key)
    if cached is not None:
        return cached
    if not cache.add('road-route-provider-rate', True, timeout=1):
        raise RouteError('Route search is busy. Please retry in a moment.')
    query = urlencode({'overview': 'full', 'geometries': 'geojson', 'steps': 'false',
                       'alternatives': 'true' if len(points) == 2 else 'false',
                       'radiuses': ';'.join(['5000'] * len(points)), 'generate_hints': 'false'})
    try:
        body = fetch_json(f'{base.rstrip("/")}/{coordinates}?{query}')
    except HTTPError as error:
        # OSRM returns HTTP 400 for pins without nearby roads. This is a
        # location problem, not a temporary provider outage.
        if error.code != 400:
            raise
        raw = error.read(2_000_001)
        if len(raw) > 2_000_000:
            raise ValueError('Map response exceeds size limit.')
        body = json.loads(raw)
        if not isinstance(body, dict) or body.get('code') not in {'NoSegment', 'NoRoute'}:
            raise
    if isinstance(body, dict) and body.get('code') == 'NoSegment':
        raise RouteError(
            'A starting or destination pin is too far from a mapped road. '
            f'Check your starting pin and ask an administrator to verify the saved map pins for: {", ".join(stop_names)}. '
            'Retry after correcting the locations.', 422)
    if not isinstance(body, dict) or body.get('code') != 'Ok' or not body.get('routes'):
        raise RouteError('No connected road route was found. Try a nearby road access point or open Google Maps.', 422)
    routes = []
    for item in body['routes'][:3]:
        duration, distance = item.get('duration'), item.get('distance')
        if any(isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0 for value in (duration, distance)):
            raise ValueError('Invalid route totals.')
        geometry = item.get('geometry', {})
        coordinates = geometry.get('coordinates')
        if geometry.get('type') != 'LineString' or not isinstance(coordinates, list) or not 2 <= len(coordinates) <= 50000:
            raise ValueError('Invalid route geometry.')
        for point in coordinates:
            if not isinstance(point, list) or len(point) != 2:
                raise ValueError('Invalid route point.')
            position(point[1], point[0])
        routes.append({'duration_seconds': round(duration), 'distance_meters': round(distance),
                       'geometry': {'type': 'LineString', 'coordinates': coordinates}})
    notice = 'Some stops are away from a mapped road. The route ends at the nearest road access point.' if any(
        isinstance(item.get('distance'), (int, float)) and item['distance'] > 250 for item in body.get('waypoints', [])
    ) else ''
    result = {'routes': routes, 'access_notice': notice}
    cache.set(key, result, timeout=3600)
    return result


@require_POST
def itinerary_route(request):
    try:
        data = json.loads(request.body)
        if not isinstance(data, dict):
            raise RouteError('Provide a valid route request.', 400)
        ids = data.get('destination_ids')
        if not isinstance(ids, list) or not 1 <= len(ids) <= 4 or any(type(item) is not int or item <= 0 for item in ids) or len(set(ids)) != len(ids):
            raise RouteError('Choose between one and four different destinations for the route.', 400)
        transport = data.get('transportation', 'private')
        if transport not in {'private', 'public', 'motorcycle', 'walking'} or type(data.get('round_trip', False)) is not bool:
            raise RouteError('Choose a valid transport and return-journey option.', 400)
        records = {item.id: item for item in local_destinations(Destination.objects.filter(id__in=ids, is_active=True, is_verified=True))}
        if len(records) != len(ids):
            raise RouteError('One or more destinations are no longer available. Refresh your itinerary.', 400)
        origin = starting_point(data)
        stops = [{'id': item_id, 'name': records[item_id].name,
                  'coordinates': position(records[item_id].latitude, records[item_id].longitude)} for item_id in ids]
        points = [origin['coordinates'], *[stop['coordinates'] for stop in stops]]
        if data.get('round_trip'):
            points.append(origin['coordinates'])
        result = road_routes(points, transport == 'walking', [stop['name'] for stop in stops])
        return JsonResponse({**result, 'origin': origin, 'stops': stops,
                             'mode': 'walking' if transport == 'walking' else 'driving',
                             'round_trip': data.get('round_trip', False), 'source': 'OSRM / OpenStreetMap'})
    except RouteError as error:
        return JsonResponse({'error': error.message}, status=error.status)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({'error': 'Provide a valid route request.'}, status=400)
    except (URLError, OSError, ValueError, TypeError, KeyError, OverflowError, AttributeError):
        return JsonResponse({'error': 'Road directions are temporarily unavailable. Retry or open the route in Google Maps.'}, status=503)
