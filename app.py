import logging
import os
import secrets
import sqlite3
from datetime import datetime, timedelta
from functools import wraps

from dotenv import load_dotenv
from flask import Flask, flash, jsonify, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from models.database import createdatabase, ensure_indexes

load_dotenv()

app = Flask(__name__)
# A fixed fallback key would let anyone who has read this file sign their own admin session cookie.
# Without SECRET_KEY, use a random key: sessions then last only until the process restarts.
app.secret_key = os.getenv('SECRET_KEY') or secrets.token_hex(32)
if not os.getenv('SECRET_KEY'):
    logging.getLogger(__name__).warning('SECRET_KEY is not set; using a random key, so sign-ins end on restart.')

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
# PARKING_DB_PATH lets tests use a throwaway database.
DB_PATH = os.getenv('PARKING_DB_PATH') or os.path.join(BASE_DIR, 'data', 'parking.db')
TIME_FORMAT = "%Y-%m-%d %H:%M:%S"
DAY_FORMAT = "%Y-%m-%d"


_indexed = set()


def databaseconn():
    if not os.path.exists(DB_PATH):
        createdatabase(DB_PATH)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    # Databases created before the indexes existed get them on first use.
    if DB_PATH not in _indexed:
        ensure_indexes(conn)
        _indexed.add(DB_PATH)
    return conn


# Legacy accounts may still hold a plain-text password; it is accepted once and
# replaced by its hash at that login.
def _is_hash(value):
    return isinstance(value, str) and (value.startswith('scrypt:') or value.startswith('pbkdf2:'))


def password_ok(stored, given):
    return check_password_hash(stored, given) if _is_hash(stored) else stored == given


def find_user(conn, email):
    """Email addresses are matched without regard to case, so A@x.com and a@x.com are one account."""
    return conn.execute("select * from USERS where lower(Email_id)=lower(?)", (email,)).fetchone()


def role_required(role):
    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            if 'user_id' not in session:
                return redirect(url_for('login'))
            if session.get('role') != role:
                flash('That page is not available for your account.', 'error')
                return redirect(home_for(session.get('role')))
            return fn(*args, **kwargs)
        return wrapper
    return decorator


def home_for(role):
    return '/admin/dashboard' if role == 'admin' else '/user/dashboard'


def parking_cost(parked_at, price, now):
    """Hours billed (whole hours, at least one) and the cost for a stay that started at `parked_at`."""
    start = datetime.strptime(parked_at, TIME_FORMAT)
    hours = max(1, int((now - start).total_seconds() // 3600))
    return hours, hours * price


def bars(rows, value_keys):
    """Scale rows for the HTML bar charts: adds `<key>_pct` for each value key."""
    peak = max([1] + [sum(r[k] for k in value_keys) for r in rows])
    out = []
    for r in rows:
        r = dict(r)
        for k in value_keys:
            r[f'{k}_pct'] = round(100 * r[k] / peak, 1)
        out.append(r)
    return out


@app.route("/")
def redirectlogin():
    if 'user_id' in session:
        return redirect(home_for(session.get('role')))
    return redirect('/login')


@app.route("/login", methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        email = request.form['email'].strip()
        password = request.form['password']
        conn = databaseconn()
        user = find_user(conn, email)
        if user and password_ok(user['Password'], password):
            if not _is_hash(user['Password']):
                conn.execute("update USERS set Password=? where id=?", (generate_password_hash(password), user['id']))
                conn.commit()
            conn.close()
            session.clear()
            session['user_id'] = user['id']
            session['role'] = user['role']
            session['name'] = user['Full_name']
            return redirect(home_for(user['role']))
        conn.close()
        flash('That email and password do not match an account.', 'error')
        return render_template('login.html', email=email), 401
    return render_template('login.html')


@app.route("/forgotpass", methods=['GET', 'POST'])
def forgotpass():
    # The name and pincode must match too, so an email address alone cannot reset a password.
    if request.method == 'POST':
        email = request.form['email_id'].strip()
        name = request.form.get('full_name', '').strip()
        pincode = request.form.get('pincode', '').strip()
        conn = databaseconn()
        info = find_user(conn, email)
        conn.close()
        if not info or info['Full_name'].strip().lower() != name.lower() or str(info['Pincode']) != pincode:
            flash('Those details do not match an account.', 'error')
            return render_template('forgotpass.html', email=email), 400
        session['reset_email'] = info['Email_id']
        return redirect('/newpass')
    return render_template('forgotpass.html')


@app.route('/newpass', methods=['GET', 'POST'])
def newpass():
    email_id = session.get('reset_email')
    if not email_id:
        return redirect('/forgotpass')
    if request.method == 'POST':
        new = request.form['new_password']
        again = request.form['password']
        if new != again:
            flash('The two passwords are different.', 'error')
            return render_template('newpass.html'), 400
        if len(new) < 4:
            flash('Use at least 4 characters.', 'error')
            return render_template('newpass.html'), 400
        conn = databaseconn()
        conn.execute('update USERS set Password=? where Email_id=?', (generate_password_hash(new), email_id))
        conn.commit()
        conn.close()
        session.pop('reset_email', None)
        flash('Password changed. Sign in with the new one.', 'ok')
        return redirect('/login')
    return render_template('newpass.html')


@app.route("/register", methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        form = {k: request.form.get(k, '').strip() for k in ('email', 'password', 'full_name', 'address', 'pincode')}
        if not all(form.values()):
            flash('Fill in every field.', 'error')
            return render_template('register.html', form=form), 400
        if not (form['pincode'].isdigit() and len(form['pincode']) == 6):
            flash('Enter a 6-digit pincode.', 'error')
            return render_template('register.html', form=form), 400
        form['email'] = form['email'].lower()
        conn = databaseconn()
        try:
            if find_user(conn, form['email']):
                raise sqlite3.IntegrityError('duplicate email')
            conn.execute("INSERT INTO USERS (Full_name,Email_id,Password,Address,Pincode) VALUES (?,?,?,?,?)",
                         (form['full_name'], form['email'], generate_password_hash(form['password']), form['address'],
                          int(form['pincode'])))
            conn.commit()
        except sqlite3.IntegrityError:
            flash('An account with this email already exists.', 'error')
            return render_template('register.html', form=form), 409
        finally:
            conn.close()
        flash('Account created. Sign in to book a spot.', 'ok')
        return redirect('/login')
    return render_template('register.html', form={})


@app.route('/logout')
def logout():
    session.clear()
    return redirect('/login')


def lot_counts(conn, lot_id):
    a = conn.execute("select count(*) from Parking_spot where lot_id=? and status='A'", (lot_id,)).fetchone()[0]
    o = conn.execute("select count(*) from Parking_spot where lot_id=? and status='O'", (lot_id,)).fetchone()[0]
    return a, o


def lot_stats(conn):
    """One row per lot: capacity, free and taken spots, completed bookings and revenue."""
    return conn.execute("""select pl.id, pl.prime_location_name as name, pl.Price as price,
        pl.maximum_number_of_spots as capacity,
        (select count(*) from Parking_spot ps where ps.lot_id=pl.id and ps.status='A') as available,
        (select count(*) from Parking_spot ps where ps.lot_id=pl.id and ps.status='O') as occupied,
        (select count(*) from Reserve_parking_spot r join Parking_spot ps on ps.id=r.spot_id
          where ps.lot_id=pl.id and r.Leaving_timestamp is not null) as completed,
        (select coalesce(sum(r.Parking_cost),0) from Reserve_parking_spot r join Parking_spot ps on ps.id=r.spot_id
          where ps.lot_id=pl.id and r.Leaving_timestamp is not null) as revenue
        from Parking_lot pl order by pl.id""").fetchall()


def parse_day(value):
    """'' -> None; 'YYYY-MM-DD' -> the same string; anything else raises ValueError."""
    if not value:
        return None
    return datetime.strptime(value, DAY_FORMAT).strftime(DAY_FORMAT)


def booking_query(user_id, status, lot_id=None, day_from=None, day_to=None):
    """SQL and parameters for a user's bookings. status is 'open', 'released' or 'all'; days are inclusive."""
    sql = """select r.*, ps.lot_id, pl.prime_location_name, pl.Price from Reserve_parking_spot r
             join Parking_spot ps on ps.id=r.spot_id join Parking_lot pl on pl.id=ps.lot_id where r.user_id=?"""
    params = [user_id]
    if status == 'open':
        sql += " and r.Leaving_timestamp is null"
    elif status == 'released':
        sql += " and r.Leaving_timestamp is not null"
    if lot_id is not None:
        sql += " and ps.lot_id=?"
        params.append(lot_id)
    if day_from:
        sql += " and r.Parking_timestamp >= ?"
        params.append(day_from)
    if day_to:
        # Timestamps compare as text, so "before the next day" covers all of day_to.
        sql += " and r.Parking_timestamp < ?"
        params.append((datetime.strptime(day_to, DAY_FORMAT) + timedelta(days=1)).strftime(DAY_FORMAT))
    return sql + " order by r.id desc", params


@app.route("/admin/dashboard")
@role_required('admin')
def admind():
    conn = databaseconn()
    lots = conn.execute("select * from Parking_lot order by id").fetchall()
    # Two queries in total rather than three per lot.
    spots_by_lot = {}
    for spot in conn.execute("select * from Parking_spot order by id"):
        spots_by_lot.setdefault(spot['lot_id'], []).append(spot)
    conn.close()
    full_lots = []
    for lot in lots:
        spots = spots_by_lot.get(lot['id'], [])
        available = sum(1 for s in spots if s['status'] == 'A')
        full_lots.append({'lot': lot, 'spots': spots, 'available': available, 'occupied': len(spots) - available})
    totals = {'lots': len(full_lots), 'spots': sum(len(x['spots']) for x in full_lots),
              'free': sum(x['available'] for x in full_lots), 'taken': sum(x['occupied'] for x in full_lots)}
    return render_template('admin_dashboard.html', lots=full_lots, totals=totals)


def lot_form():
    """Read and check the lot form; returns (values, error message)."""
    try:
        values = {
            'prime_location_name': request.form['prime_location_name'].strip(),
            'price': int(request.form['price']),
            'max_spots': int(request.form['max_spots']),
            'address': request.form['address'].strip(),
            'pincode': int(request.form['pincode']),
        }
    except (KeyError, ValueError):
        return None, 'Price, spots and pincode must be whole numbers.'
    if not values['prime_location_name'] or not values['address']:
        return None, 'Fill in every field.'
    if values['price'] < 1 or not 1 <= values['max_spots'] <= 500:
        return None, 'Price must be at least 1 and spots between 1 and 500.'
    return values, None


@app.route('/admin/add_lot', methods=['GET', 'POST'])
@role_required('admin')
def add_parking_lot():
    if request.method == 'POST':
        v, error = lot_form()
        if error:
            flash(error, 'error')
            return render_template('add_parking_lot.html', lot=request.form), 400
        conn = databaseconn()
        cur = conn.execute("INSERT INTO Parking_lot (prime_location_name,Price,Address,Pincode,"
                           "maximum_number_of_spots) VALUES (?,?,?,?,?)",
                           (v['prime_location_name'], v['price'], v['address'], v['pincode'], v['max_spots']))
        lot_id = cur.lastrowid
        conn.executemany("INSERT INTO Parking_spot (lot_id) VALUES (?)", [(lot_id,)] * v['max_spots'])
        conn.commit()
        conn.close()
        flash(f"Added {v['prime_location_name']} with {v['max_spots']} spots.", 'ok')
        return redirect('/admin/dashboard')
    return render_template('add_parking_lot.html', lot={})


@app.route('/admin/edit_lot/<int:lot_id>', methods=['GET', 'POST'])
@role_required('admin')
def edit_parking_lot(lot_id):
    conn = databaseconn()
    lot = conn.execute('select * from Parking_lot where id=?', (lot_id,)).fetchone()
    if not lot:
        conn.close()
        flash('That lot does not exist.', 'error')
        return redirect('/admin/dashboard')
    if request.method == 'POST':
        v, error = lot_form()
        if error:
            conn.close()
            flash(error, 'error')
            return render_template('edit_parking.html', lot=lot), 400
        # Count and resize under the write lock, so bookings made meanwhile cannot leave the
        # lot with more spots than its stored capacity.
        conn.execute('BEGIN IMMEDIATE')
        current = conn.execute("select count(*) from Parking_spot where lot_id=?", (lot_id,)).fetchone()[0]
        if v['max_spots'] < current:
            free, _ = lot_counts(conn, lot_id)
            remove = current - v['max_spots']
            if remove > free:
                conn.close()
                flash('Some of those spots are taken. Keep more spots, or wait until cars leave.', 'error')
                return render_template('edit_parking.html', lot=lot), 409
            conn.execute("DELETE FROM Parking_spot WHERE id IN (SELECT id FROM Parking_spot "
                         "WHERE lot_id=? AND status='A' ORDER BY id DESC LIMIT ?)", (lot_id, remove))
        elif v['max_spots'] > current:
            conn.executemany("INSERT INTO Parking_spot (lot_id) VALUES (?)", [(lot_id,)] * (v['max_spots'] - current))
        conn.execute("update Parking_lot set prime_location_name=?,Price=?,Address=?,Pincode=?,"
                     "maximum_number_of_spots=? where id=?",
                     (v['prime_location_name'], v['price'], v['address'], v['pincode'], v['max_spots'], lot_id))
        conn.commit()
        conn.close()
        flash(f"Saved {v['prime_location_name']}.", 'ok')
        return redirect('/admin/dashboard')
    conn.close()
    return render_template('edit_parking.html', lot=lot)


@app.route('/admin/delete_lot/<int:lot_id>', methods=['GET', 'POST'])
@role_required('admin')
def delete_lot(lot_id):
    conn = databaseconn()
    lot = conn.execute('select * from Parking_lot where id=?', (lot_id,)).fetchone()
    if not lot:
        conn.close()
        flash('That lot does not exist.', 'error')
        return redirect('/admin/dashboard')
    _, occupied = lot_counts(conn, lot_id)
    if request.method == 'POST':
        # Recount inside a write transaction so no booking can land between the check and the delete.
        conn.execute('BEGIN IMMEDIATE')
        _, occupied = lot_counts(conn, lot_id)
        if occupied:
            conn.close()
            flash('Some spots in this lot are taken. Delete it after every car has left.', 'error')
            return redirect('/admin/dashboard')
        conn.execute("delete from Reserve_parking_spot where spot_id in (select id from Parking_spot where lot_id=?)",
                     (lot_id,))
        conn.execute("delete from Parking_spot where lot_id=?", (lot_id,))
        conn.execute("delete from Parking_lot where id=?", (lot_id,))
        conn.commit()
        conn.close()
        flash(f"Deleted {lot['prime_location_name']}.", 'ok')
        return redirect('/admin/dashboard')
    conn.close()
    return render_template('delete_lot.html', lot=lot, occupied=occupied)


@app.route('/admin/spot/<int:spot_id>', methods=['GET', 'POST'])
@role_required('admin')
def view_delete_parking_spot(spot_id):
    conn = databaseconn()
    spot = conn.execute('select ps.*, pl.prime_location_name from Parking_spot ps '
                        'join Parking_lot pl on pl.id=ps.lot_id where ps.id=?', (spot_id,)).fetchone()
    if not spot:
        conn.close()
        flash('That spot does not exist.', 'error')
        return redirect('/admin/dashboard')
    occupied = None
    if spot['status'] == 'O':
        # The open reservation, not the spot's first-ever one.
        occupied = conn.execute("""select r.*, u.Full_name from Reserve_parking_spot r join USERS u on u.id=r.user_id
                                   where r.spot_id=? and r.Leaving_timestamp is null order by r.id desc""",
                                (spot_id,)).fetchone()
    if request.method == 'POST':
        # Delete only while still free: a driver may have booked it since the page was read.
        if conn.execute("delete from Parking_spot where id=? and status='A'", (spot_id,)).rowcount != 1:
            conn.close()
            flash('A taken spot cannot be removed.', 'error')
            return redirect(url_for('view_delete_parking_spot', spot_id=spot_id))
        conn.execute("delete from Reserve_parking_spot where spot_id=?", (spot_id,))
        # Keep the lot's capacity in step with its spots.
        conn.execute("update Parking_lot set maximum_number_of_spots=maximum_number_of_spots-1 "
                     "where id=? and maximum_number_of_spots>0", (spot['lot_id'],))
        conn.commit()
        conn.close()
        flash(f'Removed spot {spot_id}.', 'ok')
        return redirect('/admin/dashboard')
    conn.close()
    return render_template('view_delete_spot.html', spot=spot, occupied=occupied)


@app.route('/admin/users')
@role_required('admin')
def viewusers():
    conn = databaseconn()
    users = conn.execute("""select u.id,u.Email_id,u.Full_name,u.Address,u.Pincode,
                            (select count(*) from Reserve_parking_spot r
                             where r.user_id=u.id and r.Leaving_timestamp is null) as parked
                            from USERS u where role!='admin' order by u.id""").fetchall()
    conn.close()
    return render_template('view_users.html', users=users)


@app.route('/admin/search', methods=['GET', 'POST'])
@role_required('admin')
def admin_serach():
    results = None
    search_type = request.form.get('search_by', 'location')
    search_term = request.form.get('search_term', '').strip()
    if request.method == 'POST' and search_term:
        conn = databaseconn()
        if search_type == 'user_id':
            results = conn.execute("select * from USERS where id=? and role!='admin'", (search_term,)).fetchall()
        else:
            search_type = 'location'
            lots = conn.execute(
                "select pl.*,"
                " (select count(*) from Parking_spot ps where ps.lot_id=pl.id and ps.status='A') as available,"
                " (select count(*) from Parking_spot ps where ps.lot_id=pl.id and ps.status='O') as occupied"
                " from Parking_lot pl where pl.prime_location_name like ? or CAST(pl.Pincode as TEXT) like ?",
                (f'%{search_term}%', f'%{search_term}%')).fetchall()
            results = [{'lot': lot, 'occupied': lot['occupied'], 'available': lot['available']} for lot in lots]
        conn.close()
    return render_template('search_users.html', search_type=search_type, search_term=search_term, results=results)


@app.route('/admin/summary')
@role_required('admin')
def admin_summary():
    conn = databaseconn()
    rows = lot_stats(conn)
    conn.close()
    totals = {k: sum(r[k] for r in rows) for k in ('available', 'occupied', 'revenue')}
    return render_template('admin_summary.html', spots=bars(rows, ['available', 'occupied']),
                           revenue=bars(rows, ['revenue']), totals=totals)


@app.route('/admin/edit_profile', methods=['GET', 'POST'])
@app.route('/user/edit_profile', methods=['GET', 'POST'])
def edit_profile():
    if 'user_id' not in session:
        return redirect('/login')
    user_id = session['user_id']
    conn = databaseconn()
    if request.method == 'POST':
        full_name = request.form['full_name'].strip()
        address = request.form['address'].strip()
        pincode = request.form['pincode'].strip()
        password = request.form.get('password', '')
        if not (full_name and address and pincode.isdigit()):
            conn.close()
            flash('Fill in your name, address and a numeric pincode.', 'error')
            return redirect(request.path)
        conn.execute("update USERS set Full_name=?,Address=?,Pincode=? where id=?",
                     (full_name, address, int(pincode), user_id))
        # Leaving the password empty keeps the current one.
        if password:
            conn.execute("update USERS set Password=? where id=?", (generate_password_hash(password), user_id))
        conn.commit()
        conn.close()
        session['name'] = full_name
        flash('Profile saved.', 'ok')
        return redirect(home_for(session.get('role')))
    user = conn.execute("select * from USERS where id=?", (user_id,)).fetchone()
    conn.close()
    return render_template('edit_profile.html', user=user)


@app.route("/user/dashboard", methods=['GET', 'POST'])
@role_required('user')
def userd():
    user_id = session['user_id']
    history = {k: request.args.get(k, '').strip() for k in ('lot', 'from', 'to')}
    try:
        lot_id = int(history['lot']) if history['lot'] else None
        day_from, day_to = parse_day(history['from']), parse_day(history['to'])
    except ValueError:
        flash('Use a date like 2026-01-31 to filter your history.', 'error')
        history = {'lot': '', 'from': '', 'to': ''}
        lot_id = day_from = day_to = None
    conn = databaseconn()
    released = conn.execute(*booking_query(user_id, 'released', lot_id, day_from, day_to)).fetchall()
    visited = conn.execute("""select distinct pl.id, pl.prime_location_name from Reserve_parking_spot r
                              join Parking_spot ps on ps.id=r.spot_id join Parking_lot pl on pl.id=ps.lot_id
                              where r.user_id=? order by pl.prime_location_name""", (user_id,)).fetchall()
    booked = conn.execute("""select r.*, pl.prime_location_name, pl.Price from Reserve_parking_spot r
                             join Parking_spot ps on ps.id=r.spot_id join Parking_lot pl on pl.id=ps.lot_id
                             where r.user_id=? and r.Leaving_timestamp is null order by r.id desc""",
                          (user_id,)).fetchall()
    search_term = request.form.get('search_term', '').strip() if request.method == 'POST' else ''
    query = """select pl.*, (select count(*) from Parking_spot ps where ps.lot_id=pl.id and ps.status='A') as Available
               from Parking_lot pl"""
    if search_term:
        lots = conn.execute(query + " where pl.prime_location_name like ? or CAST(pl.Pincode as TEXT) like ?",
                            (f'%{search_term}%', f'%{search_term}%')).fetchall()
    else:
        lots = conn.execute(query).fetchall()
    conn.close()
    return render_template('user_dashboard.html', lots=lots, released=released, booked=booked, search_term=search_term,
                           history=history, visited=visited)


@app.route("/user/book/<int:lot_id>", methods=['GET', 'POST'])
@role_required('user')
def user_book(lot_id):
    conn = databaseconn()
    lot = conn.execute("select * from Parking_lot where id=?", (lot_id,)).fetchone()
    spot = conn.execute("select * from Parking_spot where lot_id=? and status='A' order by id", (lot_id,)).fetchone()
    if not lot or not spot:
        conn.close()
        flash('That lot has no free spots right now.' if lot else 'That lot does not exist.', 'error')
        return redirect('/user/dashboard')
    if request.method == 'POST':
        vehicle = request.form['vehicle_number'].strip().upper()
        if not vehicle:
            conn.close()
            flash('Enter a vehicle number.', 'error')
            return redirect(request.path)
        if conn.execute("select 1 from Reserve_parking_spot where vehicle_number=? and Leaving_timestamp is null",
                        (vehicle,)).fetchone():
            conn.close()
            flash(f'{vehicle} is already parked.', 'error')
            return redirect(request.path)
        # Claim the spot only if it is still free, so two drivers booking at once cannot share it.
        if conn.execute("update Parking_spot set status='O' where id=? and status='A'", (spot['id'],)).rowcount != 1:
            conn.close()
            flash('That spot was just taken. Try again.', 'error')
            return redirect(request.path)
        conn.execute("insert into Reserve_parking_spot (spot_id,user_id,vehicle_number,Parking_timestamp) "
                     "values (?,?,?,?)",
                     (spot['id'], session['user_id'], vehicle, datetime.now().strftime(TIME_FORMAT)))
        conn.commit()
        conn.close()
        flash(f"Booked a spot at {lot['prime_location_name']} for {vehicle}.", 'ok')
        return redirect('/user/dashboard')
    available, _ = lot_counts(conn, lot_id)
    conn.close()
    return render_template('user_book.html', lot=lot, spot=spot, available=available)


@app.route("/user/release/<int:reservation_id>", methods=['POST', 'GET'])
@role_required('user')
def user_release(reservation_id):
    conn = databaseconn()
    reservation = conn.execute("""select r.*, ps.lot_id, pl.prime_location_name, pl.Price from Reserve_parking_spot r
                                  join Parking_spot ps on ps.id=r.spot_id join Parking_lot pl on pl.id=ps.lot_id
                                  where r.id=?""", (reservation_id,)).fetchone()
    # Only the person who booked can see or release a reservation.
    if not reservation or reservation['user_id'] != session['user_id']:
        conn.close()
        flash('That booking was not found.', 'error')
        return redirect('/user/dashboard')
    if reservation['Leaving_timestamp']:
        conn.close()
        flash('That booking is already released.', 'error')
        return redirect('/user/dashboard')
    now = datetime.now()
    hours, cost = parking_cost(reservation['Parking_timestamp'], reservation['Price'], now)
    if request.method == 'POST':
        # Close the booking only if it is still open: a double-clicked or replayed POST must not
        # overwrite the first release's time and cost.
        closed = conn.execute("update Reserve_parking_spot set Leaving_timestamp=?,Parking_cost=? "
                              "where id=? and Leaving_timestamp is null",
                              (now.strftime(TIME_FORMAT), cost, reservation_id)).rowcount
        if closed != 1:
            conn.close()
            flash('That booking is already released.', 'error')
            return redirect('/user/dashboard')
        conn.execute("update Parking_spot set status='A' where id=?", (reservation['spot_id'],))
        conn.commit()
        conn.close()
        flash(f'Released. You paid ₹{cost}.', 'ok')
        return redirect('/user/dashboard')
    conn.close()
    return render_template('user_release.html', reservation=reservation, leaving_time=now.strftime(TIME_FORMAT),
                           cost=cost, hours=hours)


@app.route('/user/summary')
@role_required('user')
def user_summary():
    conn = databaseconn()
    rows = conn.execute("""select pl.prime_location_name as name, count(*) as used,
                           coalesce(sum(r.Parking_cost),0) as spent
                           from Reserve_parking_spot r join Parking_spot ps on ps.id=r.spot_id
                           join Parking_lot pl on pl.id=ps.lot_id
                           where r.user_id=? and r.Leaving_timestamp is not null group by pl.id order by used desc""",
                        (session['user_id'],)).fetchall()
    conn.close()
    rows = bars(rows, ['used'])
    return render_template('user_summary.html', rows=rows, visits=sum(r['used'] for r in rows),
                           spent=sum(r['spent'] for r in rows))


def api_error(status, code, message):
    return jsonify({'error': {'code': code, 'message': message}}), status


def api_auth(role=None):
    """Like role_required, but answers with a JSON error instead of a redirect."""
    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            if 'user_id' not in session:
                return api_error(401, 'unauthenticated', 'Sign in first.')
            if role and session.get('role') != role:
                return api_error(403, 'forbidden', 'Your account cannot use this endpoint.')
            return fn(*args, **kwargs)
        return wrapper
    return decorator


def int_arg(name, default=None, minimum=0, maximum=None):
    """Read an integer query parameter; raises ValueError with a readable message."""
    raw = request.args.get(name, '').strip()
    if not raw:
        return default
    if not raw.lstrip('-').isdigit():
        raise ValueError(f'{name} must be a whole number.')
    value = int(raw)
    if value < minimum or (maximum is not None and value > maximum):
        if maximum is None:
            raise ValueError(f'{name} must be at least {minimum}.')
        raise ValueError(f'{name} must be between {minimum} and {maximum}.')
    return value


def booking_json(r):
    return {'id': r['id'], 'lot_id': r['lot_id'], 'lot': r['prime_location_name'], 'spot_id': r['spot_id'],
            'vehicle_number': r['vehicle_number'], 'parked_at': r['Parking_timestamp'],
            'left_at': r['Leaving_timestamp'],
            'cost': r['Parking_cost'], 'price_per_hour': r['Price'], 'open': r['Leaving_timestamp'] is None}


@app.route('/health')
def health():
    try:
        conn = databaseconn()
        conn.execute('select 1')
        conn.close()
    except sqlite3.Error:
        return jsonify({'status': 'error', 'database': 'unavailable'}), 503
    return jsonify({'status': 'ok', 'database': 'ok'})


LOT_SORTS = {'name': 'name', 'price': 'price, name', 'available': 'available desc, name'}


@app.route('/api/lots')
@api_auth()
def api_lots():
    """Lots with free-spot counts. Filters: q (name or pincode), min_available, max_price;
    sort: name|price|available."""
    q = request.args.get('q', '').strip()
    sort = request.args.get('sort', 'name')
    if sort not in LOT_SORTS:
        return api_error(400, 'invalid_parameter', f"sort must be one of: {', '.join(LOT_SORTS)}.")
    try:
        min_available = int_arg('min_available')
        max_price = int_arg('max_price', minimum=1)
    except ValueError as e:
        return api_error(400, 'invalid_parameter', str(e))
    sql = """select * from (select pl.id, pl.prime_location_name as name, pl.Address as address, pl.Pincode as pincode,
               pl.Price as price, pl.maximum_number_of_spots as capacity,
               (select count(*) from Parking_spot ps where ps.lot_id=pl.id and ps.status='A') as available
             from Parking_lot pl) where 1=1"""
    params = []
    if q:
        sql += " and (name like ? or CAST(pincode as TEXT) like ?)"
        params += [f'%{q}%', f'%{q}%']
    if min_available is not None:
        sql += " and available >= ?"
        params.append(min_available)
    if max_price is not None:
        sql += " and price <= ?"
        params.append(max_price)
    conn = databaseconn()
    lots = conn.execute(f"{sql} order by {LOT_SORTS[sort]}", params).fetchall()
    conn.close()
    return jsonify({'lots': [dict(r) for r in lots], 'count': len(lots)})


@app.route('/api/bookings')
@api_auth('user')
def api_bookings():
    """The signed-in user's bookings. Filters: status (open|released|all), lot_id, from, to (YYYY-MM-DD);
    page, per_page."""
    status = request.args.get('status', 'all')
    if status not in ('open', 'released', 'all'):
        return api_error(400, 'invalid_parameter', 'status must be open, released or all.')
    try:
        lot_id = int_arg('lot_id', minimum=1)
        page = int_arg('page', default=1, minimum=1)
        per_page = int_arg('per_page', default=20, minimum=1, maximum=100)
    except ValueError as e:
        return api_error(400, 'invalid_parameter', str(e))
    try:
        day_from = parse_day(request.args.get('from', '').strip())
        day_to = parse_day(request.args.get('to', '').strip())
    except ValueError:
        return api_error(400, 'invalid_parameter', 'from and to must be dates like 2026-01-31.')
    sql, params = booking_query(session['user_id'], status, lot_id, day_from, day_to)
    conn = databaseconn()
    total = conn.execute(f"select count(*) from ({sql})", params).fetchone()[0]
    rows = conn.execute(f"{sql} limit ? offset ?", params + [per_page, (page - 1) * per_page]).fetchall()
    conn.close()
    return jsonify({'bookings': [booking_json(r) for r in rows], 'page': page, 'per_page': per_page, 'total': total})


@app.route('/api/bookings/<int:reservation_id>/estimate')
@api_auth('user')
def api_booking_estimate(reservation_id):
    """What releasing an open booking right now would cost."""
    conn = databaseconn()
    r = conn.execute("""select r.*, pl.Price, pl.prime_location_name from Reserve_parking_spot r
                        join Parking_spot ps on ps.id=r.spot_id join Parking_lot pl on pl.id=ps.lot_id
                        where r.id=? and r.user_id=?""", (reservation_id, session['user_id'])).fetchone()
    conn.close()
    if not r:
        return api_error(404, 'not_found', 'That booking was not found.')
    if r['Leaving_timestamp']:
        return api_error(409, 'already_released', f"That booking was released and cost {r['Parking_cost']}.")
    now = datetime.now()
    hours, cost = parking_cost(r['Parking_timestamp'], r['Price'], now)
    return jsonify({'id': r['id'], 'lot': r['prime_location_name'], 'parked_at': r['Parking_timestamp'],
                    'as_of': now.strftime(TIME_FORMAT), 'hours': hours, 'price_per_hour': r['Price'], 'cost': cost})


@app.route('/api/admin/stats')
@api_auth('admin')
def api_admin_stats():
    """Occupancy, bookings and revenue across all lots, plus a per-lot breakdown."""
    today = datetime.now().strftime(DAY_FORMAT)
    conn = databaseconn()
    lots = [dict(r) for r in lot_stats(conn)]
    users = conn.execute("select count(*) from USERS where role='user'").fetchone()[0]
    active = conn.execute("select count(*) from Reserve_parking_spot where Leaving_timestamp is null").fetchone()[0]
    revenue_today = conn.execute("select coalesce(sum(Parking_cost),0) from Reserve_parking_spot "
                                 "where Leaving_timestamp >= ?",
                                 (today,)).fetchone()[0]
    conn.close()
    spots = sum(x['available'] + x['occupied'] for x in lots)
    occupied = sum(x['occupied'] for x in lots)
    return jsonify({
        'lots': len(lots), 'spots': spots, 'available': spots - occupied, 'occupied': occupied,
        'occupancy_pct': round(100 * occupied / spots, 1) if spots else 0.0,
        'users': users, 'active_bookings': active,
        'completed_bookings': sum(x['completed'] for x in lots),
        'revenue_total': sum(x['revenue'] for x in lots), 'revenue_today': revenue_today,
        'by_lot': lots,
    })


@app.template_filter('when')
def when(value):
    if not value:
        return '—'
    try:
        return datetime.strptime(value, TIME_FORMAT).strftime('%d %b, %H:%M')
    except ValueError:
        return value


if __name__ == '__main__':
    # The Werkzeug debugger runs arbitrary code from the browser, so it is opt-in.
    app.run(debug=os.getenv('FLASK_DEBUG') == '1')
