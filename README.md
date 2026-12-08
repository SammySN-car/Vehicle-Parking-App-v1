# Vehicle Parking App — v1

A server-rendered Flask application for booking parking slots. Admins manage lots and spots; users search, book, and release reservations with automatic hourly pricing.

## Features

- **Role-based auth** — admin vs user sessions (Flask session cookies); passwords are hashed
- **Parking lots & spots** — CRUD with auto-generated spot maps; delete blocked while occupied
- **Booking flow** — search by location/pincode, book first available spot, release with cost = hours × lot price
- **Admin search** — find users or lots; live available/occupied counts
- **Summary charts** — occupancy and revenue bars drawn in HTML for each request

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

`.env` is gitignored. Never commit secrets.

## Run

```bash
python app.py
```

Open http://127.0.0.1:5000 — redirects to `/login`. The database is created on first run with an admin account `ADMIN@gmail.com` / `ADMIN123` (set `ADMIN_PASSWORD` before the first run to choose another).

Run the app from the repository root. `vehicle_parking_app_24f2006661/` is the original course-submission copy of `app.py`; it has no templates of its own and is not maintained.

## Tests

```bash
pip install pytest
python -m pytest tests
```

The tests use a throwaway database (`PARKING_DB_PATH`) and cover password hashing and the upgrade of old plain-text passwords, the reset check, who may release a booking, full lots, the delete confirmation and that every page renders.

## Interface

The same design as v2: each lot is drawn from above as a strip of painted bays, a taken bay holds a car, and vehicle numbers appear as licence plates. Barlow Condensed for headings, Public Sans for text, JetBrains Mono for plates, times and money.

## Project layout

```
Vehicle-Parking-App-v1/
  app.py              # Flask app + all routes
  models/database.py  # schema helpers
  templates/          # Jinja2 pages
  static/             # CSS + generated chart PNGs
  data/parking.db     # SQLite (gitignored)
  .env                # SECRET_KEY (gitignored)
```

## License

This code provides a simple example. It contains a single line of text for demonstration purposes. This code is intended for coursework and personal use only.
