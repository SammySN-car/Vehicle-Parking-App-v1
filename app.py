import os
import sqlite3
from datetime import datetime
from functools import wraps

from dotenv import load_dotenv
from flask import Flask, flash, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from models.database import createdatabase

load_dotenv()

app = Flask(__name__)
app.secret_key = os.getenv('SECRET_KEY', 'dev-only-change-me')

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
# PARKING_DB_PATH lets tests use a throwaway database; the default no longer depends on the working directory.
DB_PATH = os.getenv('PARKING_DB_PATH') or os.path.join(BASE_DIR, 'data', 'parking.db')
TIME_FORMAT = "%Y-%m-%d %H:%M:%S"


def databaseconn():
    if not os.path.exists(DB_PATH):
        createdatabase(DB_PATH)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


# ---------- passwords ----------
# Passwords used to be stored in plain text. New ones are hashed; an old plain-text
# password still works once and is replaced by its hash at that login.

def _is_hash(value):
    return isinstance(value, str) and (value.startswith('scrypt:') or value.startswith('pbkdf2:'))


def password_ok(stored, given):
    return check_password_hash(stored, given) if _is_hash(stored) else stored == given


# ---------- access ----------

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


# ---------- auth ----------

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
        user = conn.execute("select * from USERS where Email_id=?", (email,)).fetchone()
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
    # Knowing an email address used to be enough to set anyone's password.
    # Now the name and pincode on the account must match too.
    if request.method == 'POST':
        email = request.form['email_id'].strip()
        name = request.form.get('full_name', '').strip()
        pincode = request.form.get('pincode', '').strip()
        conn = databaseconn()
        info = conn.execute("select * from USERS where Email_id=?", (email,)).fetchone()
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
        conn = databaseconn()
        try:
            conn.execute("INSERT INTO USERS (Full_name,Email_id,Password,Address,Pincode) VALUES (?,?,?,?,?)",
                         (form['full_name'], form['email'], generate_password_hash(form['password']), form['address'], int(form['pincode'])))
            conn.commit()
        except sqlite3.IntegrityError:
            flash('An account with this email already exists.', 'error')
            return render_template('register.html', form=form), 409
        finally:
            conn.close()
        flash('Account created. Sign in to book a spot.', 'ok')
        return redirect('/login')
    # The template file is register.html; "Register.html" failed on case-sensitive systems.
    return render_template('register.html', form={})


@app.route('/logout')
def logout():
    session.clear()
    return redirect('/login')


# ---------- admin ----------

def lot_counts(conn, lot_id):
    a = conn.execute("select count(*) from Parking_spot where lot_id=? and status='A'", (lot_id,)).fetchone()[0]
    o = conn.execute("select count(*) from Parking_spot where lot_id=? and status='O'", (lot_id,)).fetchone()[0]
    return a, o


@app.route("/admin/dashboard")
@role_required('admin')
def admind():
    conn = databaseconn()
    lots = conn.execute("select * from Parking_lot order by id").fetchall()
    full_lots = []
    for lot in lots:
        spots = conn.execute("select * from Parking_spot where lot_id=? order by id", (lot['id'],)).fetchall()
        available, occupied = lot_counts(conn, lot['id'])
        full_lots.append({'lot': lot, 'spots': spots, 'available': available, 'occupied': occupied})
    conn.close()
    totals = {'lots': len(full_lots), 'spots': sum(len(l['spots']) for l in full_lots),
              'free': sum(l['available'] for l in full_lots), 'taken': sum(l['occupied'] for l in full_lots)}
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
        cur = conn.execute("INSERT INTO Parking_lot (prime_location_name,Price,Address,Pincode,maximum_number_of_spots) VALUES (?,?,?,?,?)",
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
        current = conn.execute("select count(*) from Parking_spot where lot_id=?", (lot_id,)).fetchone()[0]
        if v['max_spots'] < current:
            free = conn.execute("select count(*) from Parking_spot where lot_id=? and status='A'", (lot_id,)).fetchone()[0]
            remove = current - v['max_spots']
            if remove > free:
                conn.close()
                flash('Some of those spots are taken. Keep more spots, or wait until cars leave.', 'error')
                return render_template('edit_parking.html', lot=lot), 409
            conn.execute("DELETE FROM Parking_spot WHERE id IN (SELECT id FROM Parking_spot WHERE lot_id=? AND status='A' ORDER BY id DESC LIMIT ?)", (lot_id, remove))
        elif v['max_spots'] > current:
            conn.executemany("INSERT INTO Parking_spot (lot_id) VALUES (?)", [(lot_id,)] * (v['max_spots'] - current))
        conn.execute("update Parking_lot set prime_location_name=?,Price=?,Address=?,Pincode=?,maximum_number_of_spots=? where id=?",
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
    # Opening this address used to delete the lot straight away; now it asks first.
    conn = databaseconn()
    lot = conn.execute('select * from Parking_lot where id=?', (lot_id,)).fetchone()
    if not lot:
        conn.close()
        flash('That lot does not exist.', 'error')
        return redirect('/admin/dashboard')
    _, occupied = lot_counts(conn, lot_id)
    if request.method == 'POST':
        if occupied:
            conn.close()
            flash('Some spots in this lot are taken. Delete it after every car has left.', 'error')
            return redirect('/admin/dashboard')
        conn.execute("delete from Reserve_parking_spot where spot_id in (select id from Parking_spot where lot_id=?)", (lot_id,))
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
    spot = conn.execute('select ps.*, pl.prime_location_name from Parking_spot ps join Parking_lot pl on pl.id=ps.lot_id where ps.id=?', (spot_id,)).fetchone()
    if not spot:
        conn.close()
        flash('That spot does not exist.', 'error')
        return redirect('/admin/dashboard')
    occupied = None
    if spot['status'] == 'O':
        # The open reservation, not the spot's first-ever one.
        occupied = conn.execute("""select r.*, u.Full_name from Reserve_parking_spot r join USERS u on u.id=r.user_id
                                   where r.spot_id=? and r.Leaving_timestamp is null order by r.id desc""", (spot_id,)).fetchone()
    if request.method == 'POST':
        if spot['status'] != 'A':
            conn.close()
            flash('A taken spot cannot be removed.', 'error')
            return redirect(url_for('view_delete_parking_spot', spot_id=spot_id))
        conn.execute("delete from Reserve_parking_spot where spot_id=?", (spot_id,))
        conn.execute("delete from Parking_spot where id=?", (spot_id,))
        # Keep the lot's capacity in step with its spots.
        conn.execute("update Parking_lot set maximum_number_of_spots=maximum_number_of_spots-1 where id=? and maximum_number_of_spots>0", (spot['lot_id'],))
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
                            (select count(*) from Reserve_parking_spot r where r.user_id=u.id and r.Leaving_timestamp is null) as parked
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
            lots = conn.execute("select * from Parking_lot where prime_location_name like ? or CAST(Pincode as TEXT) like ?",
                                (f'%{search_term}%', f'%{search_term}%')).fetchall()
            results = []
            for lot in lots:
                available, occupied = lot_counts(conn, lot['id'])
                results.append({'lot': lot, 'occupied': occupied, 'available': available})
        conn.close()
    return render_template('search_users.html', search_type=search_type, search_term=search_term, results=results)


@app.route('/admin/summary')
@role_required('admin')
def admin_summary():
    # Charts are drawn in HTML per request. They used to be PNG files shared by every
    # visitor in static/, so one person could see another's chart.
    conn = databaseconn()
    rows = []
    for lot in conn.execute("select * from Parking_lot order by id").fetchall():
        available, occupied = lot_counts(conn, lot['id'])
        revenue = conn.execute("""select coalesce(sum(r.Parking_cost),0) from Reserve_parking_spot r join Parking_spot ps on ps.id=r.spot_id
                                  where ps.lot_id=? and r.Leaving_timestamp is not null""", (lot['id'],)).fetchone()[0]
        rows.append({'name': lot['prime_location_name'], 'available': available, 'occupied': occupied, 'revenue': revenue})
    conn.close()
    totals = {k: sum(r[k] for r in rows) for k in ('available', 'occupied', 'revenue')}
    return render_template('admin_summary.html', spots=bars(rows, ['available', 'occupied']), revenue=bars(rows, ['revenue']), totals=totals)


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
        conn.execute("update USERS set Full_name=?,Address=?,Pincode=? where id=?", (full_name, address, int(pincode), user_id))
        # Leaving the password empty keeps the current one (it used to be required, forcing a change).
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


# ---------- user ----------

@app.route("/user/dashboard", methods=['GET', 'POST'])
@role_required('user')
def userd():
    user_id = session['user_id']
    conn = databaseconn()
    released = conn.execute("""select r.*, pl.prime_location_name from Reserve_parking_spot r
                               join Parking_spot ps on ps.id=r.spot_id join Parking_lot pl on pl.id=ps.lot_id
                               where r.user_id=? and r.Leaving_timestamp is not null order by r.id desc""", (user_id,)).fetchall()
    booked = conn.execute("""select r.*, pl.prime_location_name, pl.Price from Reserve_parking_spot r
                             join Parking_spot ps on ps.id=r.spot_id join Parking_lot pl on pl.id=ps.lot_id
                             where r.user_id=? and r.Leaving_timestamp is null order by r.id desc""", (user_id,)).fetchall()
    search_term = request.form.get('search_term', '').strip() if request.method == 'POST' else ''
    query = """select pl.*, (select count(*) from Parking_spot ps where ps.lot_id=pl.id and ps.status='A') as Available
               from Parking_lot pl"""
    if search_term:
        lots = conn.execute(query + " where pl.prime_location_name like ? or CAST(pl.Pincode as TEXT) like ?",
                            (f'%{search_term}%', f'%{search_term}%')).fetchall()
    else:
        lots = conn.execute(query).fetchall()
    conn.close()
    return render_template('user_dashboard.html', lots=lots, released=released, booked=booked, search_term=search_term)


@app.route("/user/book/<int:lot_id>", methods=['GET', 'POST'])
@role_required('user')
def user_book(lot_id):
    conn = databaseconn()
    lot = conn.execute("select * from Parking_lot where id=?", (lot_id,)).fetchone()
    spot = conn.execute("select * from Parking_spot where lot_id=? and status='A' order by id", (lot_id,)).fetchone()
    if not lot or not spot:
        # A full lot used to crash here.
        conn.close()
        flash('That lot has no free spots right now.' if lot else 'That lot does not exist.', 'error')
        return redirect('/user/dashboard')
    if request.method == 'POST':
        vehicle = request.form['vehicle_number'].strip().upper()
        if not vehicle:
            conn.close()
            flash('Enter a vehicle number.', 'error')
            return redirect(request.path)
        if conn.execute("select 1 from Reserve_parking_spot where vehicle_number=? and Leaving_timestamp is null", (vehicle,)).fetchone():
            conn.close()
            flash(f'{vehicle} is already parked.', 'error')
            return redirect(request.path)
        conn.execute("insert into Reserve_parking_spot (spot_id,user_id,vehicle_number,Parking_timestamp) values (?,?,?,?)",
                     (spot['id'], session['user_id'], vehicle, datetime.now().strftime(TIME_FORMAT)))
        conn.execute("update Parking_spot set status='O' where id=?", (spot['id'],))
        conn.commit()
        conn.close()
        flash(f"Booked a spot at {lot['prime_location_name']} for {vehicle}.", 'ok')
        return redirect('/user/dashboard')
    available = conn.execute("select count(*) from Parking_spot where lot_id=? and status='A'", (lot_id,)).fetchone()[0]
    conn.close()
    return render_template('user_book.html', lot=lot, spot=spot, available=available)


@app.route("/user/release/<int:reservation_id>", methods=['POST', 'GET'])
@role_required('user')
def user_release(reservation_id):
    conn = databaseconn()
    reservation = conn.execute("""select r.*, ps.lot_id, pl.prime_location_name, pl.Price from Reserve_parking_spot r
                                  join Parking_spot ps on ps.id=r.spot_id join Parking_lot pl on pl.id=ps.lot_id
                                  where r.id=?""", (reservation_id,)).fetchone()
    # Only the person who booked can see or release a reservation (anyone could before).
    if not reservation or reservation['user_id'] != session['user_id']:
        conn.close()
        flash('That booking was not found.', 'error')
        return redirect('/user/dashboard')
    if reservation['Leaving_timestamp']:
        conn.close()
        flash('That booking is already released.', 'error')
        return redirect('/user/dashboard')
    now = datetime.now()
    start = datetime.strptime(reservation["Parking_timestamp"], TIME_FORMAT)
    hours = max(1, int((now - start).total_seconds() // 3600))
    cost = hours * reservation['Price']
    if request.method == 'POST':
        conn.execute("update Reserve_parking_spot set Leaving_timestamp=?,Parking_cost=? where id=?", (now.strftime(TIME_FORMAT), cost, reservation_id))
        conn.execute("update Parking_spot set status='A' where id=?", (reservation['spot_id'],))
        conn.commit()
        conn.close()
        flash(f'Released. You paid ₹{cost}.', 'ok')
        return redirect('/user/dashboard')
    conn.close()
    return render_template('user_release.html', reservation=reservation, leaving_time=now.strftime(TIME_FORMAT), cost=cost, hours=hours)


@app.route('/user/summary')
@role_required('user')
def user_summary():
    conn = databaseconn()
    rows = conn.execute("""select pl.prime_location_name as name, count(*) as used, coalesce(sum(r.Parking_cost),0) as spent
                           from Reserve_parking_spot r join Parking_spot ps on ps.id=r.spot_id join Parking_lot pl on pl.id=ps.lot_id
                           where r.user_id=? and r.Leaving_timestamp is not null group by pl.id order by used desc""", (session['user_id'],)).fetchall()
    conn.close()
    rows = bars([dict(r) for r in rows], ['used'])
    return render_template('user_summary.html', rows=rows, visits=sum(r['used'] for r in rows), spent=sum(r['spent'] for r in rows))


@app.template_filter('when')
def when(value):
    if not value:
        return '—'
    try:
        return datetime.strptime(value, TIME_FORMAT).strftime('%d %b, %H:%M')
    except ValueError:
        return value


if __name__ == '__main__':
    app.run(debug=True)
