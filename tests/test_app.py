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
    return client.post('/register', data={'email': email, 'password': 'pw12', 'full_name': name, 'address': '1 Road', 'pincode': pincode})


def login(client, email, password):
    return client.post('/login', data={'email': email, 'password': password})


def as_admin(client):
    assert login(client, 'ADMIN@gmail.com', 'ADMIN123').status_code == 302


def add_lot(client, spots=2):
    client.post('/admin/add_lot', data={'prime_location_name': 'Central', 'price': 40, 'max_spots': spots, 'address': 'Main Rd', 'pincode': 400001})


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
    assert client.post('/forgotpass', data={'email_id': 'a@example.com', 'full_name': 'Someone', 'pincode': '400001'}).status_code == 400
    assert client.post('/forgotpass', data={'email_id': 'a@example.com', 'full_name': 'asha k', 'pincode': '400001'}).status_code == 302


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
    for path in ['/admin/dashboard', '/admin/users', '/admin/search', '/admin/summary', '/admin/edit_profile', '/admin/edit_lot/1', '/admin/spot/1', '/admin/add_lot']:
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

