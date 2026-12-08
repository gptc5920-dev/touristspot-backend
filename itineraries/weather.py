"""Cached, fixed-location weather for Sergio Osmeña Sr."""

import json
import math
from datetime import datetime
from urllib.error import URLError
from urllib.request import Request, urlopen

from django.core.cache import cache
from django.http import JsonResponse
from django.views.decorators.http import require_GET


WEATHER_URL = (
    'https://api.open-meteo.com/v1/forecast'
    '?latitude=8.3000946&longitude=123.5059025'
    '&current=temperature_2m,relative_humidity_2m,precipitation,weather_code,wind_speed_10m'
    '&timezone=Asia%2FManila&temperature_unit=celsius&wind_speed_unit=kmh&precipitation_unit=mm'
    '&forecast_days=1'
)
CACHE_KEY = 'osmena-current-weather-v1'
FIELDS = ('temperature_2m', 'relative_humidity_2m', 'precipitation', 'weather_code', 'wind_speed_10m')


@require_GET
def current_weather(request):
    payload = cache.get(CACHE_KEY)
    if payload is None:
        try:
            upstream = Request(WEATHER_URL, headers={'Accept': 'application/json', 'User-Agent': 'TravelOsmena/1.0'})
            with urlopen(upstream, timeout=8) as response:
                raw = response.read(100_001)
            if len(raw) > 100_000:
                raise ValueError('Weather response exceeds size limit.')
            body = json.loads(raw)
            current = body.get('current') if isinstance(body, dict) else None
            if not isinstance(current, dict) or any(
                isinstance(current.get(field), bool)
                or not isinstance(current.get(field), (int, float))
                or not math.isfinite(current[field]) for field in FIELDS
            ):
                raise ValueError('Invalid weather readings.')
            observed_at = datetime.fromisoformat(current['time'])
            payload = {
                'location': 'Sergio Osmeña Sr., Zamboanga del Norte',
                'latitude': 8.3000946, 'longitude': 123.5059025,
                'observed_at': observed_at.isoformat(timespec='minutes') + '+08:00',
                'current': {field: current[field] for field in FIELDS},
                'source': 'https://open-meteo.com/',
            }
            cache.set(CACHE_KEY, payload, timeout=600)
        except (URLError, OSError, ValueError, KeyError, TypeError):
            return JsonResponse({'error': 'Weather is temporarily unavailable. Please try again.'}, status=503)
    return JsonResponse(payload)
