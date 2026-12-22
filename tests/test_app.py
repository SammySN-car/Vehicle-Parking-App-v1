"""Run from the repository root: python -m pytest tests"""
import os
import sqlite3
import sys
import tempfile

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DB = os.path.join(tempfile.mkdtemp(), 'test.db')
os.environ['PARKING_DB_PATH'] = DB

import app as parking  # noqa: E402


@pytest.fixture()
def client(tmp_path):
    # A fresh database file per test (Windows will not delete one that is still open).
    global DB
    DB = str(tmp_path / 'test.db')
    parking.DB_PATH = DB
    parking.app.config['TESTING'] = True
    return parking.app.test_client()


def db():
    from contextlib import closing
    return closing(sqlite3.connect(DB))


def register(client, email, name='Asha', pincode='400001'):
    return client.post('/register', data={'email': email, 'password': 'pw12', 'full_name': name, 'address': '1 Road',
                                          'pincode': pincode})


def login(client, email, password):
    return client.post('/login', data={'email': email, 'password': password})


def as_admin(client):
    assert login(client, 'ADMIN@gmail.com', 'ADMIN123').status_code == 302


def add_lot(client, spots=2):
    client.post('/admin/add_lot', data={'prime_location_name': 'Central', 'price': 40, 'max_spots': spots,
                                        'address': 'Main Rd', 'pincode': 400001})


def test_passwords_are_hashed_and_plain_text_ones_upgrade(client):
    register(client, 'a@example.com')
    with db() as c:
        stored = c.execute("select Password from USERS where Email_id='a@example.com'").fetchone()[0]
        assert stored != 'pw12' and stored.startswith(('scrypt:', 'pbkdf2:'))
        c.execute("update USERS set Password='legacy' where Email_id='a@example.com'")
        c.commit()
    assert login(client, 'a@example.com', 'legacy').status_code == 302
    with db() as c:
        assert c.execute("select Password from USERS where Email_id='a@example.com'").fetchone()[0] != 'legacy'


def test_password_reset_needs_name_and_pincode(client):
    register(client, 'a@example.com', name='Asha K', pincode='400001')
    assert client.post('/forgotpass', data={'email_id': 'a@example.com', 'full_name': 'Someone',
                                            'pincode': '400001'}).status_code == 400
    assert client.post('/forgotpass', data={'email_id': 'a@example.com', 'full_name': 'asha k',
                                            'pincode': '400001'}).status_code == 302


def test_only_the_driver_can_release_and_only_once(client):
    as_admin(client)
    add_lot(client)
    client.get('/logout')
    register(client, 'a@example.com')
    register(client, 'b@example.com', name='Ravi')
    login(client, 'a@example.com', 'pw12')
    client.post('/user/book/1', data={'vehicle_number': 'mh01'})
    client.get('/logout')
    login(client, 'b@example.com', 'pw12')
    client.post('/user/release/1')
    with db() as c:
        assert c.execute('select Leaving_timestamp from Reserve_parking_spot where id=1').fetchone()[0] is None
    client.get('/logout')
    login(client, 'a@example.com', 'pw12')
    client.post('/user/release/1')
    client.post('/user/release/1')
    with db() as c:
        assert c.execute('select Leaving_timestamp from Reserve_parking_spot where id=1').fetchone()[0] is not None
        assert c.execute("select status from Parking_spot where id=1").fetchone()[0] == 'A'


def test_booking_a_full_lot_does_not_crash(client):
    as_admin(client)
    add_lot(client, spots=1)
    client.get('/logout')
    register(client, 'a@example.com')
    login(client, 'a@example.com', 'pw12')
    client.post('/user/book/1', data={'vehicle_number': 'A1'})
    assert client.get('/user/book/1').status_code == 302


def test_delete_lot_asks_first(client):
    as_admin(client)
    add_lot(client)
    assert client.get('/admin/delete_lot/1').status_code == 200
    with db() as c:
        assert c.execute('select count(*) from Parking_lot').fetchone()[0] == 1
    client.post('/admin/delete_lot/1')
    with db() as c:
        assert c.execute('select count(*) from Parking_lot').fetchone()[0] == 0


def test_every_page_renders(client):
    as_admin(client)
    add_lot(client)
    for path in ['/admin/dashboard', '/admin/users', '/admin/search', '/admin/summary', '/admin/edit_profile',
                 '/admin/edit_lot/1', '/admin/spot/1', '/admin/add_lot']:
        assert client.get(path).status_code == 200, path
    client.get('/logout')
    for path in ['/login', '/register', '/forgotpass']:
        assert client.get(path).status_code == 200, path
    register(client, 'a@example.com')
    login(client, 'a@example.com', 'pw12')
    client.post('/user/book/1', data={'vehicle_number': 'A1'})
    for path in ['/user/dashboard', '/user/summary', '/user/edit_profile', '/user/release/1', '/user/book/1']:
        assert client.get(path).status_code == 200, path


def test_lookup_indexes_exist(client):
    client.get('/login')
    as_admin(client)
    with db() as c:
        names = {r[0] for r in c.execute("select name from sqlite_master where type='index'")}
    assert {'idx_spot_lot_status', 'idx_reserve_user', 'idx_reserve_spot', 'idx_reserve_vehicle'} <= names


def test_parking_cost_bills_whole_hours_with_a_minimum_of_one():
    from datetime import datetime
    now = datetime(2026, 1, 1, 12, 0, 0)
    assert parking.parking_cost('2026-01-01 11:50:00', 40, now) == (1, 40)
    assert parking.parking_cost('2026-01-01 09:30:00', 40, now) == (2, 80)



def parked_user(client, spots=2, vehicle='A1'):
    """Admin adds a lot; user a@example.com books one spot and stays signed in."""
    as_admin(client)
    add_lot(client, spots=spots)
    client.get('/logout')
    register(client, 'a@example.com')
    login(client, 'a@example.com', 'pw12')
    client.post('/user/book/1', data={'vehicle_number': vehicle})


def test_health_reports_ok(client):
    r = client.get('/health')
    assert r.status_code == 200 and r.get_json() == {'status': 'ok', 'database': 'ok'}


def test_api_requires_sign_in_and_role(client):
    r = client.get('/api/lots')
    assert r.status_code == 401 and r.get_json()['error']['code'] == 'unauthenticated'
    as_admin(client)
    r = client.get('/api/bookings')
    assert r.status_code == 403 and r.get_json()['error']['code'] == 'forbidden'


def test_api_lots_filters_and_sorts(client):
    as_admin(client)
    add_lot(client, spots=2)
    client.post('/admin/add_lot', data={'prime_location_name': 'Harbour', 'price': 20, 'max_spots': 5,
                                        'address': 'Dock Rd', 'pincode': 400099})
    assert [x['name'] for x in client.get('/api/lots?sort=price').get_json()['lots']] == ['Harbour', 'Central']
    assert [x['name'] for x in client.get('/api/lots?min_available=3').get_json()['lots']] == ['Harbour']
    assert [x['name'] for x in client.get('/api/lots?max_price=30').get_json()['lots']] == ['Harbour']
    assert [x['name'] for x in client.get('/api/lots?q=400001').get_json()['lots']] == ['Central']
    body = client.get('/api/lots?q=cent').get_json()
    assert body['count'] == 1 and body['lots'][0]['available'] == 2
    assert client.get('/api/lots?sort=bogus').status_code == 400
    assert client.get('/api/lots?min_available=x').get_json()['error']['code'] == 'invalid_parameter'


def test_api_bookings_filter_and_paginate(client):
    parked_user(client, vehicle='A1')
    client.post('/user/release/1')
    client.post('/user/book/1', data={'vehicle_number': 'B2'})
    body = client.get('/api/bookings').get_json()
    assert body['total'] == 2 and [b['vehicle_number'] for b in body['bookings']] == ['B2', 'A1']
    assert [b['vehicle_number'] for b in client.get('/api/bookings?status=open').get_json()['bookings']] == ['B2']
    assert [b['vehicle_number'] for b in client.get('/api/bookings?status=released').get_json()['bookings']] == ['A1']
    page2 = client.get('/api/bookings?per_page=1&page=2').get_json()
    assert page2['total'] == 2 and [b['vehicle_number'] for b in page2['bookings']] == ['A1']
    assert client.get('/api/bookings?from=2000-01-01&to=2000-01-02').get_json()['total'] == 0
    assert client.get('/api/bookings?from=31-01-2026').status_code == 400
    assert client.get('/api/bookings?per_page=500').status_code == 400


def test_api_estimate_matches_release_cost(client):
    parked_user(client)
    est = client.get('/api/bookings/1/estimate').get_json()
    assert est['hours'] == 1 and est['cost'] == 40 and est['price_per_hour'] == 40
    client.post('/user/release/1')
    assert client.get('/api/bookings/1/estimate').status_code == 409
    assert client.get('/api/bookings/99/estimate').status_code == 404


def test_api_admin_stats(client):
    parked_user(client)
    client.get('/logout')
    as_admin(client)
    s = client.get('/api/admin/stats').get_json()
    counts = (s['lots'], s['spots'], s['occupied'], s['available'], s['users'], s['active_bookings'])
    assert counts == (1, 2, 1, 1, 1, 1)
    assert s['occupancy_pct'] == 50.0 and s['revenue_total'] == 0 and s['by_lot'][0]['name'] == 'Central'


def test_dashboard_history_filters(client):
    parked_user(client, vehicle='A1')
    client.post('/user/release/1')
    assert b'A1' in client.get('/user/dashboard').data
    assert b'No bookings match that filter' in client.get('/user/dashboard?from=2000-01-01&to=2000-01-02').data
    assert b'A1' in client.get('/user/dashboard?lot=1').data
    r = client.get('/user/dashboard?from=not-a-date')
    assert r.status_code == 200 and b'A1' in r.data


def test_concurrent_release_does_not_free_a_rebooked_spot(client, monkeypatch):
    parked_user(client, spots=1, vehicle='A1')
    real_cost = parking.parking_cost

    def release_in_between(*args):
        # Another request releases the booking and a new driver takes the spot while this one runs.
        with db() as c:
            c.execute("update Reserve_parking_spot set Leaving_timestamp='2026-01-01 10:00:00', Parking_cost=40 "
                      "where id=1")
            c.execute("insert into Reserve_parking_spot (spot_id,user_id,vehicle_number,Parking_timestamp) "
                      "values (1,2,'B2','2026-01-01 10:05:00')")
            c.commit()
        return real_cost(*args)

    monkeypatch.setattr(parking, 'parking_cost', release_in_between)
    client.post('/user/release/1')
    with db() as c:
        assert c.execute('select Leaving_timestamp, Parking_cost from Reserve_parking_spot where id=1').fetchone() == (
            '2026-01-01 10:00:00', 40)
        assert c.execute('select status from Parking_spot where id=1').fetchone()[0] == 'O'


def run_before(monkeypatch, sql_start, action):
    """Run `action` once, just before the app's first statement starting with `sql_start`,
    as a concurrent request would."""
    real = parking.databaseconn
    pending = [action]

    class Conn:
        def __init__(self, conn):
            self._conn = conn

        def execute(self, sql, *args):
            starts = (sql_start,) if isinstance(sql_start, str) else sql_start
            if pending and sql.strip().lower().startswith(tuple(x.lower() for x in starts)):
                pending.pop()()
            return self._conn.execute(sql, *args)

        def __getattr__(self, name):
            return getattr(self._conn, name)

    monkeypatch.setattr(parking, 'databaseconn', lambda: Conn(real()))


def book_spot_one():
    with db() as c:
        c.execute("update Parking_spot set status='O' where id=1")
        c.execute("insert into Reserve_parking_spot (spot_id,user_id,vehicle_number,Parking_timestamp) "
                  "values (1,1,'B2','2026-01-01 10:05:00')")
        c.commit()


def test_spot_booked_while_admin_deletes_it_is_kept(client, monkeypatch):
    as_admin(client)
    add_lot(client, spots=2)
    run_before(monkeypatch, 'delete', book_spot_one)
    client.post('/admin/spot/1')
    with db() as c:
        assert c.execute('select status from Parking_spot where id=1').fetchone() == ('O',)
        assert c.execute('select count(*) from Reserve_parking_spot where spot_id=1').fetchone()[0] == 1
        assert c.execute('select maximum_number_of_spots from Parking_lot where id=1').fetchone()[0] == 2


def test_lot_booked_while_admin_deletes_it_is_kept(client, monkeypatch):
    as_admin(client)
    add_lot(client, spots=2)
    run_before(monkeypatch, 'BEGIN IMMEDIATE', book_spot_one)
    client.post('/admin/delete_lot/1')
    with db() as c:
        assert c.execute('select count(*) from Parking_lot').fetchone()[0] == 1
        assert c.execute('select count(*) from Reserve_parking_spot').fetchone()[0] == 1


def test_email_case_does_not_split_accounts(client):
    assert register(client, 'Asha@Example.com').status_code == 302
    assert login(client, 'asha@example.com', 'pw12').status_code == 302
    client.get('/logout')
    assert register(client, 'ASHA@example.COM', name='Someone').status_code == 409
    with db() as c:
        assert c.execute("select count(*) from USERS where role='user'").fetchone()[0] == 1
    assert login(client, 'admin@gmail.com', 'ADMIN123').status_code == 302
    client.get('/logout')
    assert client.post('/forgotpass', data={'email_id': 'ASHA@EXAMPLE.COM', 'full_name': 'Asha',
                                            'pincode': '400001'}).status_code == 302


def test_missing_secret_key_does_not_fall_back_to_a_known_value(tmp_path):
    import subprocess
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if os.path.exists(os.path.join(root, '.env')):
        pytest.skip('a local .env supplies SECRET_KEY')
    env = {k: v for k, v in os.environ.items() if k != 'SECRET_KEY'}
    env['PARKING_DB_PATH'] = str(tmp_path / 'x.db')
    keys = [subprocess.run([sys.executable, '-c', 'import app; print(app.app.secret_key)'], cwd=root, env=env,
                           capture_output=True, text=True, check=True).stdout.strip() for _ in range(2)]
    assert keys[0] != keys[1] and 'dev-only-change-me' not in keys and len(keys[0]) >= 32


def test_admin_pages_use_a_fixed_number_of_queries(client, monkeypatch):
    from flask import template_rendered
    parked_user(client, spots=3)
    client.get('/logout')
    as_admin(client)
    for i in range(4):
        client.post('/admin/add_lot', data={'prime_location_name': f'Extra {i}', 'price': 10, 'max_spots': 2,
                                            'address': 'Rd', 'pincode': 400001})
    statements = []
    real = parking.databaseconn

    def counting():
        conn = real()
        conn.set_trace_callback(statements.append)
        return conn

    monkeypatch.setattr(parking, 'databaseconn', counting)
    seen = []

    def record(sender, template, context, **extra):
        seen.append(context)

    with template_rendered.connected_to(record, parking.app):
        client.get('/admin/dashboard')
        assert len(statements) <= 3
        central = seen[-1]['lots'][0]
        assert (central['available'], central['occupied'], len(central['spots'])) == (2, 1, 3)
        assert seen[-1]['totals'] == {'lots': 5, 'spots': 11, 'free': 10, 'taken': 1}
        statements.clear()
        client.post('/admin/search', data={'search_by': 'location', 'search_term': '4000'})
        assert len(statements) <= 2
    assert [(r['available'], r['occupied']) for r in seen[-1]['results']][0] == (2, 1)


def test_shrinking_a_lot_while_drivers_book_keeps_capacity_in_step(client, monkeypatch):
    as_admin(client)
    add_lot(client, spots=3)

    def take_spots():
        with db() as c:
            c.execute("update Parking_spot set status='O' where lot_id=1")
            c.commit()

    run_before(monkeypatch, ('BEGIN', 'DELETE'), take_spots)
    client.post('/admin/edit_lot/1', data={'prime_location_name': 'Central', 'price': 40, 'max_spots': 2,
                                          'address': 'Main Rd', 'pincode': 400001})
    with db() as c:
        spots = c.execute('select count(*) from Parking_spot where lot_id=1').fetchone()[0]
        assert c.execute('select maximum_number_of_spots from Parking_lot where id=1').fetchone()[0] == spots
