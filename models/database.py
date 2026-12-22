import os
import sqlite3

from werkzeug.security import generate_password_hash

DEFAULT_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'data', 'parking.db')


INDEXES = (
    "CREATE INDEX IF NOT EXISTS idx_spot_lot_status ON Parking_spot(lot_id, status)",
    "CREATE INDEX IF NOT EXISTS idx_reserve_user ON Reserve_parking_spot(user_id, Leaving_timestamp)",
    "CREATE INDEX IF NOT EXISTS idx_reserve_spot ON Reserve_parking_spot(spot_id, Leaving_timestamp)",
    "CREATE INDEX IF NOT EXISTS idx_reserve_vehicle ON Reserve_parking_spot(vehicle_number, Leaving_timestamp)",
)


def ensure_indexes(conn):
    """Add the lookup indexes; safe to run on an existing database."""
    for statement in INDEXES:
        conn.execute(statement)
    conn.commit()


def createdatabase(path=DEFAULT_PATH):
    """Create the schema and the admin account. Does nothing if the database exists."""
    if os.path.exists(path):
        return
    os.makedirs(os.path.dirname(path), exist_ok=True)
    conn = sqlite3.connect(path)
    c = conn.cursor()

    c.execute("""CREATE TABLE USERS(
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              Full_name TEXT NOT NULL,
              Email_id TEXT UNIQUE NOT NULL,
              Password TEXT NOT NULL,
              Address TEXT NOT NULL,
              Pincode INTEGER NOT NULL,
              role TEXT CHECK(role IN ('admin','user'))NOT NULL DEFAULT 'user' )
    """)

    c.execute("""CREATE TABLE Parking_lot(
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              prime_location_name TEXT NOT NULL,
              Price INTEGER NOT NULL,
              Address TEXT NOT NULL,
              Pincode INTEGER NOT NULL,
              maximum_number_of_spots INTEGER NOT NULL)
              """)

    c.execute("""CREATE TABLE Parking_spot(
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              lot_id INTEGER NOT NULL,
              status TEXT CHECK(status in ('A','O')) DEFAULT 'A',
              FOREIGN KEY (lot_id) REFERENCES Parking_lot(id))
              """)

    c.execute("""CREATE TABLE Reserve_parking_spot(
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              spot_id INTEGER NOT NULL,
              user_id INTEGER NOT NULL,
              Parking_timestamp TEXT NOT NULL,
              Leaving_timestamp TEXT,
              Parking_cost INTEGER,
              vehicle_number TEXT,
              FOREIGN KEY (spot_id) REFERENCES Parking_spot(id),
              FOREIGN KEY (user_id) REFERENCES USERS(id)
              )
              """)

    # The admin password is stored hashed; set ADMIN_PASSWORD to choose it.
    c.execute("INSERT INTO USERS (Full_name,Email_id,Password,Address,Pincode,role) VALUES (?,?,?,?,?,?)",
              ('ADMIN', 'ADMIN@gmail.com', generate_password_hash(os.getenv('ADMIN_PASSWORD', 'ADMIN123')),
               'ADMINS HOME', 0, 'admin'))

    conn.commit()
    ensure_indexes(conn)
    conn.close()


if __name__ == '__main__':
    createdatabase()
