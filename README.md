# Vehicle Parking App — v1

[![CI](https://github.com/SammySN-car/Vehicle-Parking-App-v1/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/SammySN-car/Vehicle-Parking-App-v1/actions/workflows/ci.yml)

A server-rendered Flask application for booking parking slots. Admins manage lots and spots; users search, book, and release reservations with automatic hourly pricing.

## Features

- **Role-based auth** — admin vs user sessions (Flask session cookies); passwords are hashed
- **Parking lots & spots** — CRUD with auto-generated spot maps; delete blocked while occupied
- **Booking flow** — search by location/pincode, book first available spot, release with cost = hours × lot price
- **Admin search** — find users or lots; live available/occupied counts
- **Summary charts** — occupancy and revenue bars drawn in HTML for each request
- **History filters** — users filter finished bookings by lot and date range on the dashboard
- **JSON API** — lot search, booking history, release-cost estimate, admin stats and a health check (see below)

## Tech stack

| Layer | Tech |
|-------|------|
| Backend | Flask 3, SQLite (raw `sqlite3`) |
| Templates | Jinja2 |
| Charts | HTML/CSS bars (no image files) |
| Auth | Flask session |

## Setup

```bash
python -m venv venv
venv\Scripts\activate        # Windows
pip install -r requirements.txt
```

### Environment

Copy the template and set a real secret:

```bash
cp .env.example .env   # or create .env with:
# SECRET_KEY=your-long-random-string
```

`.env` is gitignored. Never commit secrets. Without `SECRET_KEY` the app picks a random key at start-up, so everyone is signed out whenever it restarts.

## Run

```bash
python app.py                  # FLASK_DEBUG=1 python app.py for the reloader and debugger
```

Open http://127.0.0.1:5000 — redirects to `/login`. Email addresses are matched without regard to case. The database is created on first run with an admin account `ADMIN@gmail.com` / `ADMIN123` (set `ADMIN_PASSWORD` before the first run to choose another).

Run the app from the repository root. `vehicle_parking_app_24f2006661/` is the original course-submission copy of `app.py`; it has no templates of its own and is not maintained.

## JSON API

All `/api/*` routes use the normal session cookie (sign in through `/login` first). Errors come back as
`{"error": {"code": "...", "message": "..."}}` with status 400, 401, 403, 404 or 409.

| Route | Who | What |
|-------|-----|------|
| `GET /health` | anyone | `{"status": "ok", "database": "ok"}`, or 503 if the database cannot be opened |
| `GET /api/lots` | signed in | Lots with free-spot counts. Query: `q` (name or pincode), `min_available`, `max_price`, `sort=name\|price\|available` |
| `GET /api/bookings` | user | Your bookings. Query: `status=open\|released\|all`, `lot_id`, `from`, `to` (`YYYY-MM-DD`, inclusive), `page`, `per_page` (max 100) |
| `GET /api/bookings/<id>/estimate` | user | What releasing an open booking now would cost (409 once released) |
| `GET /api/admin/stats` | admin | Occupancy %, active and completed bookings, total and today's revenue, per-lot breakdown |

## Tests

```bash
pip install -r requirements-dev.txt
ruff check .
python -m pytest
```

GitHub Actions runs the same lint and tests on every push and pull request (`.github/workflows/ci.yml`).

The tests use a throwaway database (`PARKING_DB_PATH`) and cover password hashing and the upgrade of old plain-text passwords, the reset check, who may release a booking, full lots, the delete confirmation, that every page renders, the lookup indexes, the cost rule, history filters, each JSON endpoint, case-insensitive emails, the admin pages' query count, and races where a booking lands while a booking is released or a spot or lot is deleted or resized.

## Interface

The same design as v2: each lot is drawn from above as a strip of painted bays, a taken bay holds a car, and vehicle numbers appear as licence plates. Barlow Condensed for headings, Public Sans for text, JetBrains Mono for plates, times and money.

## Project layout

```
Vehicle-Parking-App-v1/
  app.py              # Flask app + all routes
  models/database.py  # schema helpers
  templates/          # Jinja2 pages
  static/             # CSS and images
  data/parking.db     # SQLite (gitignored)
  .env                # SECRET_KEY (gitignored)
```

## License

This code provides a simple example. It contains a single line of text for demonstration purposes. This code is intended for coursework and personal use only.
