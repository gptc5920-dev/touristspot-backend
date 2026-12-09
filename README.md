# Travel Osmena Itinerary Builder

Travel Osmena is a Django API and React client for staff-managed tourist destinations and personalized itinerary generation. The planner only uses active, verified destination records from the local database. No destination seed data is shipped.

Visitors can open a Discover destination by clicking its photo or name to see its full visitor information and six supporting photo slots. Staff can upload, replace, or remove these photos in the destination editor after saving the destination. Photo changes save immediately; each photo accepts JPG, PNG, or WebP up to 5 MB. Photos use the configured persistent media storage. Apply migration `0014_destinationphoto` when deploying this feature.

## Configuration

From the repository root, copy `back-end/.env.example` to `back-end/.env` and set values appropriate for the environment. Django loads that file for local development without overriding variables already supplied by the process. The application uses MySQL through the `MYSQL_*` settings in that file; Django 5.2 requires MySQL 8.0.11 or newer. `DJANGO_SECRET_KEY` is required whenever `APP_ENV` is not `development`. In production, set `APP_DEBUG=false`, `SECURE_SSL_REDIRECT=true`, and an appropriate positive `SECURE_HSTS_SECONDS` only after HTTPS is working.

The frontend uses `VITE_API_URL`, which defaults to the Django API proxy at `/api`. To override it, copy `frontend/.env.example` to `frontend/.env`; keep frontend variables separate because Vite exposes `VITE_*` values to browser code.

## Nixpacks deployment

Deploy this `back-end` repository as its own Nixpacks application. The tracked
`nixpacks.toml` selects Python 3.13 and runs `deploy/start.sh`. The application
uses the pure-Python PyMySQL driver to connect to the attached MySQL service, so
the image does not compile or bundle native MySQL client libraries. Startup
waits briefly for MySQL, applies migrations,
collects Django static files, and binds Gunicorn to the platform-provided
`PORT` on all interfaces.

Nixpacks builds the application image; it does not create the database. Attach
a supported MySQL service and configure these production variables in the
hosting dashboard:

```dotenv
APP_ENV=production
APP_DEBUG=false
DJANGO_SECRET_KEY=replace-with-a-long-random-secret
ALLOWED_HOSTS=api.touristspot.site
CSRF_TRUSTED_ORIGINS=https://touristspot.site
CORS_ALLOWED_ORIGINS=https://touristspot.site
CORS_ALLOW_CREDENTIALS=true
CSRF_COOKIE_DOMAIN=.touristspot.site
FRONTEND_URL=https://touristspot.site
MYSQL_DATABASE=tourist
MYSQL_USER=travel_app
MYSQL_PASSWORD=replace-with-the-database-password
MYSQL_HOST=replace-with-the-database-host
MYSQL_PORT=3306
MYSQL_ALLOW_LEGACY_MARIADB=false
SECURE_SSL_REDIRECT=true
SECURE_HSTS_SECONDS=31536000
```

Do not set a fixed production `PORT`; the hosting platform should inject it.
After deployment, `https://api.touristspot.site/` should return the API service
summary and `/api/health/` should report both the service and database as
healthy. Interactive Swagger documentation is available at `/api/docs/`, and
the OpenAPI 3.1 JSON document is available at `/api/schema/`. Configure the frontend build with
`VITE_API_URL=https://api.touristspot.site/api`. User-uploaded media requires a
persistent volume mounted at the application's `media/` directory, or an
external object-storage backend.

XAMPP's bundled MariaDB 10.4 is below Django 5.2's officially supported
minimum. Local XAMPP development can opt into the project's narrow version-gate
adapter with `MYSQL_ALLOW_LEGACY_MARIADB=true`. Keep this disabled for MySQL 8,
supported MariaDB releases, Docker, and production.

## Local development

Install the Python dependencies, then create a UTF-8 MySQL database and a dedicated local user. Replace the example password here and in `back-end/.env`:

```powershell
cd back-end
python -m pip install -r requirements.txt
mysql -u root -p
```

```sql
CREATE DATABASE tourist CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER 'travel_app'@'localhost' IDENTIFIED BY 'replace-with-a-strong-database-password';
GRANT ALL PRIVILEGES ON tourist.* TO 'travel_app'@'localhost';
```

Apply the schema and create the first administrator:

```powershell
python manage.py migrate
python manage.py createsuperuser
```

Start the API and frontend together from one terminal:

```powershell
cd ..\frontend
npm.cmd install
npm.cmd run dev
```

`npm.cmd run dev` starts Django on `127.0.0.1:8000` and Vite on its displayed local URL. To run only one service, use `npm.cmd run dev:api` or `npm.cmd run dev:web`; the frontend-only command requires Django to already be running on port `8000`.

The public planner is available at `/`. The separate React administration workspace is available at `/admin-dashboard/` and renders only after the current session is verified as a staff administrator. Django's `/admin/` route remains reserved for the built-in Django administration site.

## Migrating an existing SQLite database

The primary database is always MySQL. To preserve records from the former `db.sqlite3`, expose it temporarily through the export-only alias, then import the resulting fixture after running MySQL migrations:

```powershell
cd back-end
$env:SQLITE_MIGRATION_PATH = (Resolve-Path .\db.sqlite3).Path
$env:PYTHONUTF8 = '1'
python manage.py dumpdata --database sqlite_legacy --natural-foreign --natural-primary --exclude contenttypes --exclude auth.permission --output sqlite-export.json
Remove-Item Env:SQLITE_MIGRATION_PATH
Remove-Item Env:PYTHONUTF8
python manage.py migrate
python manage.py loaddata sqlite-export.json
```

Keep both `db.sqlite3` and `sqlite-export.json` private; both are excluded from Git and Docker build contexts.

Destination covers and logos use Django's configured default storage and public `/media/` URLs. Local development defaults to filesystem storage under `MEDIA_ROOT` (`media/`). Docker installations can keep `MEDIA_STORAGE=filesystem` with a persistent media volume.

### Nixpacks uploaded photos and logos

The Nixpacks configuration and `deploy/start.sh` default to `MEDIA_STORAGE=database`. Photo contents are saved in the existing MySQL database, so they survive application container rebuilds without a persistent filesystem mount. Django serves them from the same public `/media/` URLs even with debug mode disabled. No external storage credentials are needed.

Startup applies the `StoredMedia` migration, checks database media reads/writes, and runs `python manage.py import_media` before starting Gunicorn. The import copies locally available, referenced originals into the database without changing their URLs. It never replaces an image already stored in the database. The recovery manifest in `deploy/media-recovery.json` restores the two confirmed missing `Luoip.jpg` references from the original already tracked in this repository; its SHA-256 must match before import.

After redeployment:

1. Open the affected cover and logo URLs on the API domain and confirm they return images.
2. Run `python manage.py check_media_storage --check-files` in the API container to identify any other missing originals. An empty image field means no photo has been assigned; upload it from the admin workspace.
3. Upload a new cover, restart/redeploy the backend, and open the same image URL again to verify persistence.

Database image storage is intended for this small cover/logo collection, with the existing 5 MB cover and 2 MB logo limits. Include the `StoredMedia` table in MySQL backups. Images increase database size and backup time; use object storage for a large image library. MySQL must allow packets large enough for the supported uploads.

For a deployment with persistent disk, explicitly set `MEDIA_STORAGE=filesystem` and `MEDIA_ROOT` to the mounted directory. If Nginx fronts database storage, proxy `/media/` to Django instead of using a filesystem alias.

For separate frontend and backend services, build the frontend with `VITE_API_URL=https://api.touristspot.site/api`. Itinerary stops, map entries, and recommendations resolve uploaded photo URLs against that API domain.

For a different frontend origin, set `CSRF_TRUSTED_ORIGINS` to a comma-separated list of full origins (including scheme and port). Development trusts `http://localhost:5173` and `http://127.0.0.1:5173` by default.

Password reset links use `FRONTEND_URL` and expire after `PASSWORD_RESET_TIMEOUT` seconds (one hour by default). Development prints reset emails in the Django terminal. For production, configure the SMTP `EMAIL_*` values shown in `.env.example` and use `django.core.mail.backends.smtp.EmailBackend`. Checked “Remember me” sessions last `REMEMBER_ME_SECONDS` seconds (14 days by default); unchecked sessions expire when the browser closes.

Sign in with the staff account's unique username (recommended) or email, open `/admin-dashboard/`, and add real tourism-office destination records. If legacy accounts share an email, use the username. Only records that are both active and verified are available to the planner.

## API endpoints

| Endpoint | Purpose |
| --- | --- |
| `GET /api/docs/` | Interactive Swagger UI API viewer |
| `GET /api/schema/` | Machine-readable OpenAPI 3.1 schema |
| `GET /api/health/` | Safe service health summary |
| `GET /api/destinations/` | Active, verified destinations |
| `GET /api/weather/` | Current weather for Sergio Osmeña Sr., cached for 10 minutes |
| `GET /api/locations/provinces/?q=...` | Philippine provinces, optionally filtered by name |
| `GET /api/locations/municipalities/?province_code=...` | Cities and municipalities in a province; parent filter is optional |
| `GET /api/locations/barangays/?municipality_code=...` | Barangays in a city or municipality; parent code is required |
| `POST /api/itineraries/generate/` | Validated deterministic itinerary generation |
| `POST /api/itineraries/route/` | Road geometry, duration, distance, and available alternatives from the starting point to verified destinations |
| `GET/POST /api/itineraries/` | Authenticated user's saved itineraries |
| `POST /api/auth/login/` | CSRF-protected session sign-in |
| `POST /api/auth/password-reset/` | Request a password reset email |
| `POST /api/auth/password-reset/confirm/` | Set a password using a one-time reset token |
| `GET/POST/PATCH /api/admin/...` | Staff-only destination administration |
| `GET /api/admin/destinations/map/?latitude=...&longitude=...` | Staff-only coordinate validation and redirect to Google Maps |

Location responses contain `data`, `count`, and `source`. PSGC codes are 10-digit strings. The public lookups use [PSGC Cloud v2](https://psgc.cloud/api-docs/v2) and cache each list for 24 hours; the admin form also permits a manual address when the provider is unavailable. Destinations store selected location codes alongside their display address, so existing records remain valid.

## Known limitations

The hybrid recommender combines destination content, patterns from similar saved itineraries, and the traveler's live trip context. Its collaborative component automatically uses a cold-start fallback until relevant saved itineraries exist. Rankings remain deterministic and explainable; no private traveler identity is returned with collaborative signals.

The scheduler does not call an external LLM or traffic provider. Scheduling still uses approximate transfer times. A separate on-demand route endpoint calculates road directions for the map after generation, using the chosen start pin (or geocoding the typed starting location) and the ordered, active, verified destination IDs. The chosen start coordinates also reach the itinerary recommender. Map travel times cover road travel only and exclude visits, live traffic, and public transit schedules; they may differ from the scheduler's rough transfer estimates. Walking uses a separate walking profile; public transport and motorcycle selections display driving estimates with an explanatory note. Single-destination routes request alternatives; multiple stops and return journeys follow the selected stop order.

Route geometry and distance/duration come from OSRM using OpenStreetMap roads. Locations are cached for 24 hours and routes for an hour. The default Nominatim and FOSSGIS services require attribution, identifiable requests, and light use (at most one request per second). Requests are throttled through Django's cache. Configure a shared cache across workers/instances to coordinate throttling, or set the `TRAVEL_*_URL` variables in `.env.example` to your own compatible services for higher-volume production. Satellite imagery and place labels use Esri services with visible attribution; users can switch to OpenStreetMap streets. Unavailable providers and disconnected roads show a retry message and Google Maps directions link rather than a fabricated line or time.

Weather is displayed separately and does not change itinerary scheduling. The public weather endpoint uses Open-Meteo at the fixed Sergio Osmeña Sr. coordinates, validates responses, and caches them for 10 minutes. Provider failures return a retryable 503 response. The landing page also embeds Windy's rain forecast map. These integrations require outbound HTTPS access; no API keys are required for these public endpoints.

The location picker uses Leaflet with OpenStreetMap tiles, including drag, zoom, keyboard navigation, and pin selection. Map tiles and forecast maps require an internet connection. The picker retains manual coordinates when tiles are unavailable. In destination management, Open full map calls the staff-only map API, which validates the current draft coordinates and returns a 302 redirect to the Google Maps URLs API. The map opens in a new tab, preserving unsaved destination details; no saved record or Google API key is needed. The planner's Download PDF action exports the generated itinerary as an A4 document with trip preferences, timed stops, group costs, alternatives, and page numbers. PDF generation runs in the browser and does not require a backend PDF service.

## Verification

```powershell
cd back-end
python manage.py check
python manage.py makemigrations --check --dry-run
python manage.py test
cd ..\frontend
npm.cmd run lint
npm.cmd run build
```
