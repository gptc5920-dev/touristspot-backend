import json
from datetime import time, timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.utils import timezone

from .business import normalize_offerings, offering_cost
from .models import BusinessRequirement, Destination, TouristProfile
from .recommender import HybridRecommendationEngine


class PanelRecommendationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.staff = get_user_model().objects.create_user('panel-admin', is_staff=True)
        cls.tourist = get_user_model().objects.create_user('panel-tourist')
        cls.spot = Destination.objects.create(name='Local garden', description='A local garden with rooms and food.',
            category='Nature & eco-tourism', interests=['nature'], address='Sergio Osmeña Sr.',
            latitude='8.30', longitude='123.50', area='Poblacion', opening_time=time(7), closing_time=time(20),
            operating_days=['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'],
            visit_minutes=60, entrance_fee=50, is_active=True, is_verified=True,
            offerings=normalize_offerings([
                {'kind': 'food', 'name': 'Meal', 'price_min': 100, 'price_max': 150, 'unit': 'per_person'},
                {'kind': 'room', 'name': 'Double room', 'price_min': 1000, 'price_max': 1200, 'unit': 'per_room', 'capacity': 2, 'available_units': 2},
                {'kind': 'camping', 'name': 'Tent', 'price_min': 300, 'price_max': 400, 'unit': 'per_room', 'capacity': 3, 'available_units': 2},
                {'kind': 'service', 'name': 'Guided hike', 'price_min': 200, 'price_max': 300, 'unit': 'per_group'},
            ]))

    def payload(self, **changes):
        data = {'travel_date': (timezone.localdate() + timedelta(days=1)).isoformat(),
            'starting_location': 'Town center', 'start_time': '08:00', 'end_time': '18:00',
            'travel_days': 1, 'travelers': 2, 'adults': 1, 'children': 1, 'seniors': 0,
            'interests': ['nature'], 'companion': 'family', 'transportation': 'walking', 'pace': 'balanced', 'language': 'English',
            'latitude': '8.30', 'longitude': '123.50'}
        data.update(changes)
        return data

    def generate(self, **changes):
        return self.client.post('/api/itineraries/generate/', json.dumps(self.payload(**changes)), content_type='application/json')

    def test_food_group_ranges_and_selected_services_are_estimated(self):
        response = self.generate(selected_services=[{'destination_id': self.spot.id, 'name': 'Guided hike'}])
        self.assertEqual(response.status_code, 200, response.content)
        budget = response.json()['itinerary']['budget']
        self.assertEqual(budget['entrance_fees'], 100)
        self.assertEqual(budget['food_and_drinks'], 900)
        self.assertEqual(budget['services'], 300)
        self.assertEqual((budget['total_min'], budget['total_max']), (900, 1300))
        self.assertTrue(budget['complete'])

    def test_three_day_trip_has_dates_nights_capacity_and_checkout(self):
        response = self.generate(travel_days=3, travelers=3, adults=1, children=1, seniors=1)
        self.assertEqual(response.status_code, 200, response.content)
        itinerary = response.json()['itinerary']
        self.assertEqual(len(itinerary['days']), 3)
        self.assertEqual(itinerary['summary']['nights'], 2)
        start = timezone.localdate() + timedelta(days=1)
        self.assertEqual([day['date'] for day in itinerary['days']], [(start + timedelta(days=i)).isoformat() for i in range(3)])
        room = next(item for item in itinerary['budget']['items'] if item['category'] == 'accommodation')
        self.assertEqual(room['rooms_required'], 2)
        self.assertEqual(room['max'], 4800)
        checkin = next(stop for stop in itinerary['stops'] if stop['type'] == 'accommodation')
        self.assertIn((start + timedelta(days=2)).isoformat(), checkin['check_out_at'])
        self.assertTrue(any(stop['type'] == 'checkout' for stop in itinerary['days'][-1]['stops']))
        self.assertEqual(itinerary['days'][1]['origin']['label'], self.spot.name)
        self.assertEqual(itinerary['summary']['adults'], 1)

    def test_camping_option_uses_tent_capacity_and_nightly_price(self):
        response = self.generate(travel_days=2, accommodation_type='camping', travelers=3, adults=3, children=0)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()['itinerary']['budget']['accommodation'], 400)

    def test_unavailable_accommodation_is_not_invented(self):
        response = self.generate(travel_days=2, travelers=5, adults=5, children=0)
        self.assertEqual(response.status_code, 422, response.content)
        self.assertIn('accommodation', response.json()['message'])

    def test_budget_limit_includes_food_and_lodging(self):
        response = self.generate(travel_days=2, budget=1300)
        self.assertEqual(response.status_code, 422, response.content)
        self.assertIn('exceeds', response.json()['message'])

    def test_unknown_prices_are_incomplete_and_not_free(self):
        self.spot.offerings = []
        self.spot.save(update_fields=['offerings'])
        response = self.generate(transportation='private')
        self.assertEqual(response.status_code, 200)
        budget = response.json()['itinerary']['budget']
        self.assertFalse(budget['complete'])
        self.assertIsNone(budget['food_and_drinks'])
        self.assertIsNone(budget['transportation'])

    def test_fuel_uses_mode_distance_efficiency_and_vehicle_count(self):
        first = self.generate(transportation='private', latitude='8.31', fuel_price_per_liter=60, fuel_efficiency_km_per_liter=10, vehicles=1)
        second = self.generate(transportation='private', latitude='8.31', fuel_price_per_liter=60, fuel_efficiency_km_per_liter=10, vehicles=2)
        self.assertEqual(first.status_code, 200, first.content)
        self.assertGreater(first.json()['itinerary']['budget']['transportation'], 0)
        self.assertAlmostEqual(second.json()['itinerary']['budget']['transportation'], 2 * first.json()['itinerary']['budget']['transportation'])

    def test_public_transport_uses_listed_per_transfer_rates_or_daily_allowance(self):
        self.spot.offerings += [{'kind': 'transport', 'name': 'Local transfer', 'unit': 'per_person', 'price_min': '20', 'price_max': '30'}]
        self.spot.save(update_fields=['offerings'])
        response = self.generate(transportation='public')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()['itinerary']['budget']['transportation'], 120)
        response = self.generate(transportation='public', transport_budget_per_day=100)
        self.assertEqual(response.json()['itinerary']['budget']['transportation'], 100)

    def test_lunch_and_return_fit_within_daily_hours(self):
        response = self.generate(start_time='11:00', end_time='13:00')
        self.assertEqual(response.status_code, 200, response.content)
        stops = response.json()['itinerary']['stops']
        self.assertTrue(any(stop['type'] == 'meal' for stop in stops))
        self.assertEqual(stops[-1]['end'], '1:00 PM')
        response = self.generate(start_time='11:00', end_time='12:59')
        self.assertEqual(response.status_code, 422, response.content)

    def test_staff_edit_removes_manual_verification_and_rejects_outside_municipality(self):
        self.client.force_login(self.staff)
        response = self.client.patch(f'/api/admin/destinations/{self.spot.id}/', json.dumps({'is_verified': False}), content_type='application/json')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(response.json()['destination']['is_verified'])
        response = self.client.patch(f'/api/admin/destinations/{self.spot.id}/', json.dumps({'municipality_code': '0907120000'}), content_type='application/json')
        self.assertEqual(response.status_code, 400, response.content)

    def test_invalid_group_counts_days_and_estimates_are_rejected(self):
        for changes in [{'adults': 3}, {'children': -1}, {'children': True}, {'travelers': 2.5},
                        {'travel_days': 1.5}, {'travel_days': True}, {'travel_days': 15},
                        {'fuel_efficiency_km_per_liter': 0}, {'fuel_price_per_liter': 'NaN'},
                        {'travel_date': '9999-12-31', 'travel_days': 2},
                        {'adults': '9' * 5000}, {'accommodation_destination': '9' * 5000},
                        {'selected_services': [{'destination_id': self.spot.id, 'name': 'Invented service'}]}]:
            with self.subTest(changes=changes):
                response = self.generate(**changes)
                self.assertEqual(response.status_code, 400, response.content)

    def test_destination_open_on_later_trip_day_is_allowed(self):
        start = timezone.localdate() + timedelta(days=1)
        later = Destination.objects.create(name='Second day tour', description='Open only on the second travel day.',
            category='Nature', interests=['nature'], address='Local road', latitude='8.301', longitude='123.501',
            opening_time=time(8), closing_time=time(18), operating_days=[(start + timedelta(days=1)).strftime('%A')],
            visit_minutes=60, entrance_fee=0, area='Poblacion', is_active=True, is_verified=True)
        response = self.generate(travel_days=2, preferred_destinations=[later.id])
        self.assertEqual(response.status_code, 200, response.content)
        stop = next(stop for stop in response.json()['itinerary']['stops'] if stop.get('id') == later.id)
        self.assertEqual(stop['date'], (start + timedelta(days=1)).isoformat())

    def test_explicit_outside_destinations_are_never_selected(self):
        self.spot.municipality_code = '0907120000'
        self.spot.save(update_fields=['municipality_code'])
        self.assertEqual(self.client.get('/api/destinations/').json()['destinations'], [])
        response = self.generate(preferred_destinations=[self.spot.id])
        self.assertEqual(response.status_code, 400)
        self.assertIn('outside', response.json()['errors']['preferred_destinations'][0])

    def test_uncoded_legacy_destination_appears_in_admin_attention_queue(self):
        self.spot.municipality_code = ''
        self.spot.save(update_fields=['municipality_code'])
        self.client.force_login(self.staff)
        response = self.client.get('/api/admin/dashboard/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['stats']['ready_destinations'], 0)
        self.assertEqual(response.json()['stats']['pending_destinations'], 1)
        self.assertEqual(response.json()['attention_items'][0]['issue'], 'Confirm municipality')

    def test_offerings_reject_invalid_ranges_and_capacity(self):
        for changes in [{'price_min': -1}, {'price_max': 10}, {'price_max': 'NaN'}, {'capacity': 0}, {'available_units': 1.5}]:
            with self.subTest(changes=changes), self.assertRaises(ValidationError):
                normalize_offerings([{'name': 'Room', 'kind': 'room', 'unit': 'per_room', 'price_min': 100, 'price_max': 200,
                                     'capacity': 2, 'available_units': 2, **changes}])
        offering = normalize_offerings([{'name': 'Room', 'kind': 'room', 'unit': 'per_room', 'price_min': 100, 'price_max': 200, 'capacity': 2, 'available_units': 2}])[0]
        self.assertEqual(offering_cost(offering, 3), (Decimal(200), Decimal(400)))
        self.assertIsNone(offering_cost(offering, 5))

    def test_rating_count_does_not_boost_match_score(self):
        self.spot.average_rating, self.spot.review_count = 4.5, 1
        engine = HybridRecommendationEngine(self.payload())
        first = engine.rank([self.spot])[0].score
        self.spot.review_count = 500
        self.assertEqual(first, engine.rank([self.spot])[0].score)

    def test_preferences_accept_trip_length_without_available_time_fields(self):
        self.client.force_login(self.tourist)
        data = {'selected_interests': ['nature'], 'preferred_categories': ['Nature & eco-tourism'], 'budget_min': 0, 'budget_max': 2000,
                'travel_pace': 'balanced', 'transportation_preference': 'walking', 'traveler_type': 'solo', 'preferred_language': 'English',
                'travel_days': 2, 'accommodation_type': 'camping'}
        response = self.client.post('/api/tourist/preferences/', json.dumps(data), content_type='application/json')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(TouristProfile.objects.get(user=self.tourist).travel_days, 2)
        response = self.client.get('/api/tourist/recommendations/')
        self.assertTrue(all(item['match_tier'] in {'', 'Best Match'} for item in response.json()['recommendations']))

    def test_permits_are_private_and_persist_without_public_urls(self):
        url = f'/api/admin/destinations/{self.spot.id}/requirements/'
        self.assertEqual(self.client.get(url).status_code, 401)
        self.client.force_login(self.tourist)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.client.force_login(self.staff)
        upload = SimpleUploadedFile('permit.pdf', b'%PDF-1.4\nBusiness permit', content_type='application/pdf')
        response = self.client.post(url, {'title': 'Business permit', 'kind': 'business_permit', 'file': upload})
        self.assertEqual(response.status_code, 201, response.content)
        document = response.json()['requirement']
        self.assertNotIn('url', document)
        detail_url = f"{url}{document['id']}/"
        response = self.client.get(detail_url)
        self.assertEqual(b''.join(response.streaming_content), b'%PDF-1.4\nBusiness permit')
        self.assertEqual(response['Cache-Control'], 'private, no-store')
        self.client.force_login(self.tourist)
        self.assertEqual(self.client.get(detail_url).status_code, 403)
        self.assertEqual(self.client.delete(detail_url).status_code, 403)
        self.client.force_login(self.staff)
        self.assertEqual(self.client.delete(detail_url).status_code, 200)
        self.assertFalse(BusinessRequirement.objects.exists())

    def test_invalid_permit_upload_is_rejected(self):
        self.client.force_login(self.staff)
        response = self.client.post(f'/api/admin/destinations/{self.spot.id}/requirements/',
            {'title': 'Bad permit', 'kind': 'business_permit', 'file': SimpleUploadedFile('permit.pdf', b'not a pdf')})
        self.assertEqual(response.status_code, 400)
        self.assertFalse(BusinessRequirement.objects.exists())
