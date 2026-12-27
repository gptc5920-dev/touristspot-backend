import json
from datetime import time, timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from .models import Destination, DestinationVisit, SavedItinerary, TouristProfile
from .recommender import HybridRecommendationEngine
from .activities import matching_activities


class VisitsAndActivityTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.owner = get_user_model().objects.create_user('visit-owner')
        cls.other = get_user_model().objects.create_user('another-tourist')
        cls.staff = get_user_model().objects.create_user('visit-staff', is_staff=True)
        cls.destination = Destination.objects.create(name='Local trail', description='A locally listed walking and hiking route.',
            category='Nature & eco-tourism', categories=['Nature & eco-tourism'], interests=['nature'],
            address='Sergio Osmeña Sr.', area='Poblacion', latitude='8.3', longitude='123.5',
            opening_time=time(7), closing_time=time(18), operating_days=['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'],
            visit_minutes=60, entrance_fee=0, activities=['Hiking', 'Nature walk'], is_active=True, is_verified=True)
        TouristProfile.objects.create(user=cls.owner, onboarding_completed=True, interests=['nature'],
            preferred_categories=['Nature & eco-tourism'], budget_min=0, budget_max=1000, preferred_activities=['Hiking'])

    def record(self, **changes):
        payload = {'destination_id': self.destination.pk, 'visited_on': timezone.localdate().isoformat(), **changes}
        return self.client.post('/api/tourist/visits/', json.dumps(payload), content_type='application/json')

    def test_visits_require_a_tourist_session(self):
        self.assertEqual(self.client.get('/api/tourist/visits/').status_code, 401)
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get('/api/tourist/visits/').status_code, 403)

    def test_records_actual_visits_and_updates_instead_of_duplicating(self):
        self.client.force_login(self.owner)
        self.assertEqual(self.record().status_code, 201)
        earlier = (timezone.localdate() - timedelta(days=7)).isoformat()
        self.assertEqual(self.record(visited_on=earlier).status_code, 200)
        response = self.client.get('/api/tourist/visits/')
        self.assertEqual(response.json()['count'], 1)
        self.assertEqual(response.json()['visits'][0]['visited_on'], earlier)
        self.assertEqual(response.json()['visits'][0]['destination_id'], self.destination.pk)

    def test_history_cannot_be_read_or_removed_by_another_tourist(self):
        self.client.force_login(self.owner)
        self.record()
        self.client.force_login(self.other)
        self.assertEqual(self.client.get('/api/tourist/visits/').json()['visits'], [])
        self.assertEqual(self.client.delete(f'/api/tourist/visits/{self.destination.pk}/').status_code, 404)
        self.assertEqual(self.record(owner=self.owner.pk).status_code, 400)
        self.assertEqual(DestinationVisit.objects.filter(owner=self.owner).count(), 1)

    def test_future_dates_unknown_records_and_outside_destinations_are_rejected(self):
        self.client.force_login(self.owner)
        for changes in [{'visited_on': (timezone.localdate() + timedelta(days=1)).isoformat()}, {'visited_on': 'not-a-date'}, {'destination_id': True}, {'destination_id': 999999}]:
            with self.subTest(changes=changes):
                self.assertEqual(self.record(**changes).status_code, 400)
        self.destination.municipality_code = '0907120000'
        self.destination.save(update_fields=['municipality_code'])
        self.assertEqual(self.record().status_code, 400)

    def test_saved_plans_do_not_automatically_count_as_visits(self):
        SavedItinerary.objects.create(owner=self.owner, name='Planned future trip', travel_date=timezone.localdate(), itinerary={'map': [{'id': self.destination.pk}]})
        self.client.force_login(self.owner)
        self.assertEqual(self.client.get('/api/tourist/visits/').json()['count'], 0)

    def test_inactive_destination_remains_in_private_history(self):
        self.client.force_login(self.owner)
        self.record()
        self.destination.is_active = False
        self.destination.save(update_fields=['is_active'])
        response = self.client.get('/api/tourist/visits/')
        self.assertEqual(response.json()['count'], 1)
        self.assertFalse(response.json()['visits'][0]['is_active'])
        self.assertEqual(self.client.delete(f'/api/tourist/visits/{self.destination.pk}/').status_code, 200)

    def test_activity_aliases_match_listed_services_and_camping(self):
        self.assertEqual(matching_activities(self.destination, ['Walking', 'Hiking', 'Swimming']), ['Walking', 'Hiking'])
        self.destination.activities = []
        self.destination.offerings = [{'kind': 'service', 'name': 'Guided hike'}, {'kind': 'camping', 'name': 'Tent'}]
        self.assertEqual(matching_activities(self.destination, ['Hiking', 'Guided tour', 'Camping']), ['Hiking', 'Guided tour', 'Camping'])

    def test_activity_preferences_survive_save_and_recommendation_round_trip(self):
        self.client.force_login(self.owner)
        payload = {'selected_interests': ['nature'], 'preferred_categories': ['Nature & eco-tourism'], 'preferred_activities': ['Walking'],
            'budget_min': 0, 'budget_max': 1000, 'travel_pace': 'balanced', 'transportation_preference': 'walking',
            'traveler_type': 'solo', 'preferred_language': 'English', 'travel_days': 1, 'accommodation_type': 'room'}
        response = self.client.put('/api/tourist/preferences/', json.dumps(payload), content_type='application/json')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()['preferences']['preferred_activities'], ['Walking'])
        response = self.client.get('/api/tourist/recommendations/')
        self.assertEqual(response.json()['recommendations'][0]['destination_id'], self.destination.pk)
        self.assertIn('Walking', response.json()['recommendations'][0]['recommendation_reason'])
        payload['preferred_activities'] = ['Swimming']
        self.client.put('/api/tourist/preferences/', json.dumps(payload), content_type='application/json')
        self.assertEqual(self.client.get('/api/tourist/recommendations/').json()['recommendations'], [])
        with patch('itineraries.views.build_preference_recommendations', side_effect=TimeoutError):
            self.assertEqual(self.client.get('/api/tourist/recommendations/').json()['recommendations'], [])

    def test_invalid_activities_do_not_create_invalid_profiles_or_plans(self):
        self.client.force_login(self.owner)
        for activities in [['Invented activity'], ['Hiking', 'Hiking'], 'Hiking', [None]]:
            with self.subTest(activities=activities):
                response = self.client.post('/api/itineraries/generate/', json.dumps({'activities': activities}), content_type='application/json')
                self.assertEqual(response.status_code, 400)
                self.assertIn('activities', response.json()['errors'])

    def test_planner_filters_unselected_destinations_by_requested_activities(self):
        response = self.client.post('/api/itineraries/generate/', json.dumps({'travel_date': timezone.localdate().isoformat(),
            'starting_location': 'Town center', 'latitude': 8.3, 'longitude': 123.5, 'start_time': '08:00', 'end_time': '17:00',
            'interests': ['nature'], 'activities': ['Swimming'], 'transportation': 'walking', 'pace': 'balanced', 'language': 'English'}), content_type='application/json')
        self.assertEqual(response.status_code, 422, response.content)

    def test_matching_activity_improves_score_for_otherwise_identical_destinations(self):
        self.destination.average_rating, self.destination.review_count = None, 0
        without = HybridRecommendationEngine({'interests': ['nature'], 'activities': ['Swimming']}).rank([self.destination])[0]
        with_match = HybridRecommendationEngine({'interests': ['nature'], 'activities': ['Hiking']}).rank([self.destination])[0]
        self.assertGreater(with_match.score, without.score)
