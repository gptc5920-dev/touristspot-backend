import json
from io import BytesIO
from unittest.mock import patch
from urllib.error import URLError

from django.core.cache import cache
from django.test import SimpleTestCase

from .weather import CACHE_KEY, WEATHER_URL


class WeatherTests(SimpleTestCase):
    def setUp(self):
        cache.delete(CACHE_KEY)
        self.addCleanup(cache.delete, CACHE_KEY)

    def readings(self, **overrides):
        current = dict(time='2026-12-08T14:00', temperature_2m=28.2, relative_humidity_2m=82,
                       precipitation=1.4, weather_code=61, wind_speed_10m=9.2)
        current.update(overrides)
        return BytesIO(json.dumps({'current': current}).encode())

    @patch('itineraries.weather.urlopen')
    def test_public_weather_is_fixed_to_osmena_and_cached(self, upstream):
        upstream.return_value = self.readings()
        first = self.client.get('/api/weather/?latitude=0&longitude=0')
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.json()['current']['temperature_2m'], 28.2)
        self.assertEqual(first.json()['observed_at'], '2026-12-08T14:00+08:00')
        self.assertEqual(upstream.call_args.args[0].full_url, WEATHER_URL)
        self.assertEqual(self.client.get('/api/weather/').json(), first.json())
        self.assertEqual(upstream.call_count, 1)

    @patch('itineraries.weather.urlopen', side_effect=URLError('offline'))
    def test_outage_returns_retryable_error(self, upstream):
        self.assertEqual(self.client.get('/api/weather/').status_code, 503)
        self.assertIsNone(cache.get(CACHE_KEY))

    @patch('itineraries.weather.urlopen')
    def test_incomplete_or_invalid_data_is_not_shown_as_weather(self, upstream):
        for value in (None, 'hot', True, float('nan')):
            with self.subTest(value=value):
                upstream.return_value = self.readings(temperature_2m=value)
                self.assertEqual(self.client.get('/api/weather/').status_code, 503)
                self.assertIsNone(cache.get(CACHE_KEY))
