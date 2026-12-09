import json
from copy import deepcopy
from datetime import time
from io import BytesIO
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlparse

from django.core.cache import cache
from django.test import TestCase

from .models import Destination


class RoadRouteTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.first = Destination.objects.create(name='River park', description='A verified nature stop.', category='Nature',
            interests=['nature'], address='Sergio Osmena Sr.', latitude=8.31, longitude=123.53,
            opening_time=time(8), closing_time=time(17), visit_minutes=60, entrance_fee=0, is_active=True, is_verified=True)
        cls.second = Destination.objects.create(name='Mountain viewpoint', description='A verified viewpoint.', category='Nature',
            interests=['nature'], address='Sergio Osmena Sr.', latitude=8.32, longitude=123.54,
            opening_time=time(8), closing_time=time(17), visit_minutes=60, entrance_fee=0, is_active=True, is_verified=True)

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.payload = {'starting_location': 'Sergio Osmena Sr.', 'latitude': 8.300095, 'longitude': 123.505903,
                        'destination_ids': [self.first.id], 'transportation': 'private', 'round_trip': False}
        self.provider = {'code': 'Ok', 'routes': [{'duration': 420.5, 'distance': 3210.4,
            'geometry': {'type': 'LineString', 'coordinates': [[123.505903, 8.300095], [123.52, 8.305], [123.53, 8.31]]}}],
            'waypoints': [{'distance': 0}, {'distance': 5}]}

    def route(self, **changes):
        return self.client.post('/api/itineraries/route/', json.dumps({**self.payload, **changes}), content_type='application/json')

    @patch('itineraries.routing.fetch_json')
    def test_pin_routes_use_road_geometry_and_cache_provider_result(self, upstream):
        upstream.return_value = self.provider
        response = self.route()
        self.assertEqual(response.status_code, 200, response.content)
        data = response.json()
        self.assertEqual(data['origin']['coordinates'], [8.300095, 123.505903])
        self.assertEqual(data['routes'][0]['geometry'], self.provider['routes'][0]['geometry'])
        self.assertEqual(data['routes'][0]['distance_meters'], 3210)
        self.assertEqual(data['routes'][0]['duration_seconds'], 420)
        self.assertEqual(data['stops'][0]['id'], self.first.id)
        self.assertIn('123.505903,8.300095;123.530000,8.310000', upstream.call_args.args[0])
        self.assertEqual(parse_qs(urlparse(upstream.call_args.args[0]).query)['alternatives'], ['true'])
        self.assertEqual(self.route().json(), data)
        self.assertEqual(upstream.call_count, 1)

    @patch('itineraries.routing.fetch_json')
    def test_multiple_stops_keep_order_and_return_journey(self, upstream):
        upstream.return_value = self.provider
        response = self.route(destination_ids=[self.second.id, self.first.id], round_trip=True)
        self.assertEqual(response.status_code, 200)
        self.assertEqual([item['id'] for item in response.json()['stops']], [self.second.id, self.first.id])
        url = upstream.call_args.args[0]
        self.assertIn('123.505903,8.300095;123.540000,8.320000;123.530000,8.310000;123.505903,8.300095', url)
        self.assertEqual(parse_qs(urlparse(url).query)['alternatives'], ['false'])

    @patch('itineraries.routing.fetch_json')
    def test_typed_start_is_geocoded_and_cached(self, upstream):
        upstream.side_effect = [[{'lat': '8.300095', 'lon': '123.505903', 'display_name': 'Town center'}], self.provider]
        response = self.route(latitude='', longitude='')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['origin']['label'], 'Town center')
        self.assertEqual(self.route(latitude='', longitude='').status_code, 200)
        self.assertEqual(upstream.call_count, 2)
        query = parse_qs(urlparse(upstream.call_args_list[0].args[0]).query)
        self.assertEqual(query['q'], ['Sergio Osmena Sr.'])
        self.assertEqual(query['countrycodes'], ['ph'])

    @patch('itineraries.routing.fetch_json')
    def test_walking_uses_walking_provider(self, upstream):
        upstream.return_value = self.provider
        self.assertEqual(self.route(transportation='walking').json()['mode'], 'walking')
        self.assertIn('/routed-foot/', upstream.call_args.args[0])

    @patch('itineraries.routing.fetch_json')
    def test_invalid_coordinates_and_unavailable_destinations_are_rejected_before_provider(self, upstream):
        for changes in [{'latitude': 'NaN'}, {'latitude': 91}, {'longitude': ''}, {'destination_ids': []},
                        {'destination_ids': [True]}, {'destination_ids': [self.first.id] * 2},
                        {'destination_ids': [999999]}, {'round_trip': 'yes'}, {'transportation': 'flying'}]:
            with self.subTest(changes=changes):
                self.assertEqual(self.route(**changes).status_code, 400)
        self.first.is_active = False
        self.first.save()
        self.assertEqual(self.route().status_code, 400)
        upstream.assert_not_called()

    @patch('itineraries.routing.fetch_json', side_effect=URLError('offline'))
    def test_provider_outage_returns_retryable_error_without_fake_route(self, upstream):
        response = self.route()
        self.assertEqual(response.status_code, 503)
        self.assertNotIn('routes', response.json())

    @patch('itineraries.routing.fetch_json')
    def test_unroutable_pins_explain_saved_location_problem_instead_of_outage(self, upstream):
        self.first.longitude = -56.490623
        self.first.save()
        upstream.side_effect = HTTPError('https://routing.example/route', 400, 'Bad Request', {},
            BytesIO(json.dumps({'code': 'NoSegment', 'message': 'No matching segment'}).encode()))
        response = self.route()
        self.assertEqual(response.status_code, 422)
        self.assertIn(self.first.name, response.json()['error'])
        self.assertIn('saved map pins', response.json()['error'])
        self.assertNotIn('temporarily unavailable', response.json()['error'])
        self.assertNotIn('routes', response.json())
        self.first.refresh_from_db()
        self.assertEqual(float(self.first.longitude), -56.490623)

    @patch('itineraries.routing.fetch_json')
    def test_provider_http_no_route_is_a_location_error(self, upstream):
        upstream.side_effect = HTTPError('https://routing.example/route', 400, 'Bad Request', {},
            BytesIO(json.dumps({'code': 'NoRoute'}).encode()))
        response = self.route()
        self.assertEqual(response.status_code, 422)
        self.assertIn('No connected road route', response.json()['error'])

    @patch('itineraries.routing.fetch_json')
    def test_other_provider_http_failures_remain_service_errors(self, upstream):
        for status, body in [(500, {'code': 'NoSegment'}), (400, {'code': 'InvalidValue'}), (400, None)]:
            with self.subTest(status=status, body=body):
                cache.clear()
                upstream.side_effect = HTTPError('https://routing.example/route', status, 'Provider error', {},
                    BytesIO(json.dumps(body).encode()))
                response = self.route()
                self.assertEqual(response.status_code, 503)
                self.assertNotIn('routes', response.json())

    @patch('itineraries.routing.fetch_json')
    def test_disconnected_roads_and_unresolved_origins_explain_the_problem(self, upstream):
        upstream.return_value = {'code': 'NoRoute'}
        self.assertEqual(self.route().status_code, 422)
        cache.clear()
        upstream.return_value = []
        response = self.route(latitude='', longitude='')
        self.assertEqual(response.status_code, 422)
        self.assertIn('pin', response.json()['error'])

    @patch('itineraries.routing.fetch_json')
    def test_malformed_provider_geometry_is_rejected(self, upstream):
        for bad_point in [[181, 8], [123, float('nan')], ['bad', 8]]:
            cache.clear()
            body = deepcopy(self.provider)
            body['routes'][0]['geometry']['coordinates'][0] = bad_point
            upstream.return_value = body
            self.assertEqual(self.route().status_code, 503)

    def test_malformed_request_and_wrong_method(self):
        for body in ['null', '[]', '{bad']:
            self.assertEqual(self.client.post('/api/itineraries/route/', body, content_type='application/json').status_code, 400)
        self.assertEqual(self.client.get('/api/itineraries/route/').status_code, 405)
