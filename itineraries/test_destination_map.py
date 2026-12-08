from urllib.parse import parse_qs, urlparse

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse


class DestinationMapTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.staff = get_user_model().objects.create_user(username='map-admin', is_staff=True)
        cls.tourist = get_user_model().objects.create_user(username='map-tourist')

    def setUp(self):
        self.url = reverse('admin-destination-map')
        self.coordinates = {'latitude': '8.300095', 'longitude': '123.505903'}

    def test_staff_can_open_unsaved_draft_coordinates(self):
        self.client.force_login(self.staff)
        response = self.client.get(self.url, {**self.coordinates, 'url': 'https://example.com/'})
        self.assertEqual(response.status_code, 302)
        destination = urlparse(response['Location'])
        self.assertEqual(destination.scheme, 'https')
        self.assertEqual(destination.netloc, 'www.google.com')
        self.assertEqual(destination.path, '/maps/search/')
        self.assertEqual(parse_qs(destination.query), {'api': ['1'], 'query': ['8.300095,123.505903']})
        self.assertEqual(response['Cache-Control'], 'no-store')

    def test_guests_and_tourists_cannot_use_staff_map_api(self):
        self.assertEqual(self.client.get(self.url, self.coordinates).status_code, 401)
        self.client.force_login(self.tourist)
        self.assertEqual(self.client.get(self.url, self.coordinates).status_code, 403)

    def test_invalid_or_missing_coordinates_do_not_redirect(self):
        self.client.force_login(self.staff)
        for field, values in [('latitude', ['', ' ', 'NaN', 'Infinity', '91', '-91', 'bad', '1' * 33]),
                              ('longitude', ['', '-Infinity', '181', '-181'])]:
            for value in values:
                with self.subTest(field=field, value=value):
                    response = self.client.get(self.url, {**self.coordinates, field: value})
                    self.assertEqual(response.status_code, 400)
                    self.assertNotIn('Location', response.headers)
        self.assertEqual(self.client.get(self.url).status_code, 400)

    def test_zero_and_boundary_coordinates_are_valid(self):
        self.client.force_login(self.staff)
        for latitude, longitude in [(0, 0), (-90, 180), (90, -180)]:
            with self.subTest(latitude=latitude, longitude=longitude):
                self.assertEqual(self.client.get(self.url, {'latitude': latitude, 'longitude': longitude}).status_code, 302)

    def test_map_api_only_accepts_get(self):
        self.client.force_login(self.staff)
        self.assertEqual(self.client.post(self.url, self.coordinates).status_code, 405)
