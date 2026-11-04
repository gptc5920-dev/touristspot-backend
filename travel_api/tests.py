import os
import re
import runpy
import tempfile
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from django.core.files.base import ContentFile
from django.core.files.storage import StorageHandler
from django.core.management import call_command, CommandError
from django.db import connection
from django.test import RequestFactory, SimpleTestCase, override_settings

from itineraries.urls import urlpatterns as itinerary_urlpatterns

from .views import api_root


class DatabaseDriverTests(SimpleTestCase):
    def test_mysql_backend_uses_pymysql(self):
        self.assertEqual(connection.Database.__name__, 'pymysql')


class ProductionMediaStorageTests(SimpleTestCase):
    def test_startup_creates_and_checks_configured_media_directory(self):
        with tempfile.TemporaryDirectory() as parent, self.settings(MEDIA_ROOT=Path(parent) / 'media'):
            output = StringIO()
            call_command('check_media_storage', stdout=output)
            self.assertIn('readable and writable', output.getvalue())
            self.assertEqual(list((Path(parent) / 'media').iterdir()), [])

    def test_startup_rejects_an_unwritable_media_directory(self):
        with tempfile.TemporaryDirectory() as media_root, self.settings(MEDIA_ROOT=media_root):
            with patch('tempfile.TemporaryFile', side_effect=PermissionError('read-only media')):
                with self.assertRaisesMessage(CommandError, 'MEDIA_ROOT is not readable and writable'):
                    call_command('check_media_storage', stdout=StringIO())

    def test_production_configuration_can_store_uploaded_files(self):
        with patch.dict(os.environ, {'APP_DEBUG': 'false'}):
            production = runpy.run_path(str(Path(__file__).with_name('settings.py')))

        with tempfile.TemporaryDirectory() as media_root, self.settings(MEDIA_ROOT=media_root):
            storage = StorageHandler(backends=production['STORAGES'])['default']
            name = storage.save('destinations/cover.png', ContentFile(b'cover image'))
            self.assertEqual((Path(media_root) / name).read_bytes(), b'cover image')
            self.assertTrue(storage.url(name).endswith('/destinations/cover.png'))

    @override_settings(DEBUG=False, SECURE_SSL_REDIRECT=False)
    def test_uploaded_media_is_publicly_served_in_production(self):
        with tempfile.TemporaryDirectory() as media_root, self.settings(MEDIA_ROOT=media_root):
            cover = Path(media_root) / 'destinations' / '2026' / '09' / 'cover.png'
            cover.parent.mkdir(parents=True)
            cover.write_bytes(b'cover image')
            private = Path(media_root) / 'private.txt'
            private.write_bytes(b'not public')
            branding = Path(media_root) / 'branding' / 'logo.webp'
            branding.parent.mkdir()
            branding.write_bytes(b'public logo')
            response = self.client.get('/media/destinations/2026/09/cover.png')
            self.assertEqual(response.status_code, 200)
            self.assertEqual(b''.join(response.streaming_content), b'cover image')
            logo_response = self.client.get('/media/branding/logo.webp')
            self.assertEqual(logo_response.status_code, 200)
            self.assertEqual(b''.join(logo_response.streaming_content), b'public logo')
            self.assertEqual(self.client.get('/media/destinations/2026/09/missing.png').status_code, 404)
            self.assertEqual(self.client.get('/media/private.txt').status_code, 404)
            self.assertEqual(self.client.get('/media/destinations/2026/09/private.txt').status_code, 404)


class ApiRootTests(SimpleTestCase):
    def setUp(self):
        self.request_factory = RequestFactory()

    def test_api_root_reports_health_endpoint(self):
        response = api_root(self.request_factory.get('/'))

        self.assertEqual(response.status_code, 200)
        self.assertJSONEqual(response.content, {
            'service': 'Travel Osmena API',
            'status': 'online',
            'health': '/api/health/',
        })

    def test_api_root_accepts_head_health_checks(self):
        response = api_root(self.request_factory.head('/'))

        self.assertEqual(response.status_code, 200)


class ApiDocumentationTests(SimpleTestCase):
    @override_settings(
        ALLOWED_HOSTS=['api.touristspot.site'],
        SECURE_SSL_REDIRECT=False,
    )
    def test_openapi_schema_lists_the_existing_api(self):
        response = self.client.get(
            '/api/schema/',
            secure=True,
            HTTP_HOST='api.touristspot.site',
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers['Content-Type'], 'application/json')
        schema = response.json()
        self.assertEqual(schema['openapi'], '3.1.0')
        self.assertEqual(schema['servers'][0]['url'], 'https://api.touristspot.site')
        self.assertIn('/api/health/', schema['paths'])
        self.assertIn('/api/auth/login/', schema['paths'])
        self.assertIn('/api/admin/destinations/{destination_id}/', schema['paths'])
        self.assertIn('sessionCookie', schema['components']['securitySchemes'])
        self.assertIn('csrfHeader', schema['components']['securitySchemes'])
        application_paths = {
            '/api/' + re.sub(r'<[^:>]+:([^>]+)>', r'{\1}', str(pattern.pattern))
            for pattern in itinerary_urlpatterns
        }
        self.assertTrue(application_paths.issubset(schema['paths']))
        operation_ids = [
            operation['operationId']
            for path_item in schema['paths'].values()
            for operation in path_item.values()
        ]
        self.assertEqual(len(operation_ids), len(set(operation_ids)))
        photo_upload = schema['paths']['/api/admin/destinations/{destination_id}/photos/{position}/']['post']
        slot_parameter = next(parameter for parameter in photo_upload['parameters'] if parameter['name'] == 'position')
        self.assertEqual(slot_parameter['schema'], {'type': 'integer', 'minimum': 0, 'maximum': 5})
        self.assertEqual(schema['components']['schemas']['Destination']['properties']['supporting_photos']['maxItems'], 6)

    def test_swagger_ui_loads_the_local_schema(self):
        response = self.client.get('/api/docs/')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'SwaggerUIBundle')
        self.assertContains(response, '/api/schema/')
        self.assertEqual(response.headers['X-Robots-Tag'], 'noindex, nofollow')
        self.assertIn("connect-src 'self'", response.headers['Content-Security-Policy'])


class CorsConfigurationTests(SimpleTestCase):
    @override_settings(
        CORS_ALLOWED_ORIGINS=['https://touristspot.site'],
        CORS_ALLOW_CREDENTIALS=True,
    )
    def test_frontend_origin_is_allowed_with_credentials(self):
        response = self.client.options(
            '/api/auth/csrf/',
            HTTP_ORIGIN='https://touristspot.site',
            HTTP_ACCESS_CONTROL_REQUEST_METHOD='GET',
        )

        self.assertEqual(
            response.headers['Access-Control-Allow-Origin'],
            'https://touristspot.site',
        )
        self.assertEqual(response.headers['Access-Control-Allow-Credentials'], 'true')
