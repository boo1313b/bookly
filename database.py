
import asyncio
import sqlite3

from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

DB_PATH = Path(__file__).with_name("bookly.db")
LOCAL_TZ = timezone(timedelta(hours=5))


def local_now():
    return datetime.now(LOCAL_TZ)


def now_text():
    return local_now().strftime("%Y-%m-%d %H:%M")


def connect():
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _init_db():
    with closing(connect()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")

        conn.execute("""
            CREATE TABLE IF NOT EXISTS services (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                price INTEGER NOT NULL
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS masters (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                experience INTEGER NOT NULL
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS bookings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                service_id INTEGER NOT NULL REFERENCES services(id),
                master_id INTEGER NOT NULL REFERENCES masters(id),
                booking_date TEXT NOT NULL,
                booking_time TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'active'
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS schedule (
                master_id INTEGER NOT NULL REFERENCES masters(id),
                weekday INTEGER NOT NULL,
                start_hour INTEGER NOT NULL,
                end_hour INTEGER NOT NULL,
                PRIMARY KEY(master_id, weekday)
            )
        """)

        columns = {
            row[1] for row in
            conn.execute("PRAGMA table_info(bookings)")
        }

        for name, definition in (
            ("reminded", "INTEGER DEFAULT 0"),
            ("booking_price", "INTEGER"),
            ("user_name", "TEXT"),
            ("username", "TEXT"),
        ):
            if name not in columns:
                conn.execute(
                    f"ALTER TABLE bookings ADD COLUMN {name} {definition}"
                )

        conn.execute("DROP INDEX IF EXISTS unique_booking")

        conn.execute("""
            CREATE UNIQUE INDEX unique_booking
            ON bookings(master_id, booking_date, booking_time)
            WHERE status IN ('active', 'pending')
        """)

        conn.executemany("""
            INSERT OR IGNORE INTO services VALUES (?, ?, ?)
        """, [
            (1, "Мужская стрижка", 4000),
            (2, "Стрижка бороды", 2000),
            (3, "Стрижка и борода", 5500),
            (4, "Укладка", 1500)
        ])

        conn.executemany("""
            INSERT OR IGNORE INTO masters VALUES (?, ?, ?)
        """, [
            (1, "Александр", 5),
            (2, "Максим", 3)
        ])

        conn.execute("""
            UPDATE bookings
            SET booking_price = (
                SELECT price FROM services
                WHERE id = bookings.service_id
            )
            WHERE booking_price IS NULL
        """)


async def init_db():
    await asyncio.to_thread(_init_db)


def _query(sql, params):
    with closing(connect()) as conn:
        return conn.execute(sql, params).fetchall()


async def query(sql, params=()):
    return await asyncio.to_thread(_query, sql, params)


def _execute(sql, params):
    with closing(connect()) as conn, conn:
        return conn.execute(sql, params).rowcount


async def execute(sql, params=()):
    return await asyncio.to_thread(_execute, sql, params)


async def get_services():
    return await query(
        "SELECT id, name, price FROM services ORDER BY id"
    )


async def get_masters():
    return await query(
        "SELECT id, name, experience FROM masters ORDER BY id"
    )


def booking_dates():
    today = local_now().date()

    return [
        (today + timedelta(days=i)).isoformat()
        for i in range(7)
    ]


def _available_times(conn, master_id, day):
    if day not in booking_dates():
        return []

    if not conn.execute(
        "SELECT 1 FROM masters WHERE id = ?",
        (master_id,)
    ).fetchone():
        return []

    weekday = date.fromisoformat(day).weekday() + 1

    schedule = conn.execute("""
        SELECT start_hour, end_hour FROM schedule
        WHERE master_id = ? AND weekday = ?
    """, (master_id, weekday)).fetchone()

    start, end = schedule or (10, 21)

    taken = {
        row[0] for row in conn.execute("""
            SELECT booking_time FROM bookings
            WHERE master_id = ?
            AND booking_date = ?
            AND status IN ('active', 'pending')
        """, (master_id, day))
    }

    return [
        f"{hour:02d}:00"
        for hour in range(start, end)
        if f"{hour:02d}:00" not in taken
        and f"{day} {hour:02d}:00" > now_text()
    ]


def _free_times(master_id, day):
    with closing(connect()) as conn:
        return _available_times(conn, master_id, day)


async def available_times(master_id, day):
    return await asyncio.to_thread(
        _free_times, master_id, day
    )


def _create_booking(user_id, service_id, master_id,
                    day, time, price, name, username):

    with closing(connect()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")

        if time not in _available_times(conn, master_id, day):
            return None

        service = conn.execute(
            "SELECT price FROM services WHERE id = ?",
            (service_id,)
        ).fetchone()

        if not service or service[0] != price:
            return None

        existing = conn.execute("""
            SELECT 1 FROM bookings
            WHERE user_id = ?
            AND booking_date = ?
            AND booking_time = ?
            AND status IN ('active', 'pending')
        """, (user_id, day, time)).fetchone()

        if existing:
            return None

        try:
            return conn.execute("""
                INSERT INTO bookings (
                    user_id, service_id, master_id,
                    booking_date, booking_time,
                    booking_price, status,
                    user_name, username
                )
                VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, ?)
            """, (
                user_id, service_id, master_id,
                day, time, price, name, username
            )).lastrowid

        except sqlite3.IntegrityError:
            return None


async def create_booking(user_id, service_id, master_id,
                         day, time, price,
                         name=None, username=None):

    return await asyncio.to_thread(
        _create_booking,
        user_id, service_id, master_id,
        day, time, price, name, username
    )


async def get_bookings(user_id):
    return await query("""
        SELECT b.id, s.name, m.name, b.booking_date,
               b.booking_time, b.booking_price, b.status
        FROM bookings b
        JOIN services s ON s.id = b.service_id
        JOIN masters m ON m.id = b.master_id
        WHERE b.user_id = ?
        AND b.status IN ('active', 'pending')
        AND b.booking_date || ' ' || b.booking_time > ?
        ORDER BY b.booking_date, b.booking_time
    """, (user_id, now_text()))


async def cancel_booking(user_id, booking_id):
    return await execute("""
        UPDATE bookings SET status = 'cancelled'
        WHERE id = ?
        AND user_id = ?
        AND status IN ('active', 'pending')
        AND booking_date || ' ' || booking_time > ?
    """, (
        booking_id, user_id, now_text()
    )) == 1


ADMIN_SELECT = """
    SELECT b.id, b.user_id, s.name, m.name,
           b.booking_date, b.booking_time,
           b.booking_price, b.status,
           b.user_name, b.username
    FROM bookings b
    JOIN services s ON s.id = b.service_id
    JOIN masters m ON m.id = b.master_id
"""


async def get_admin_booking(booking_id):
    rows = await query(
        ADMIN_SELECT + " WHERE b.id = ?",
        (booking_id,)
    )

    return rows[0] if rows else None


async def get_admin_bookings():
    return await query(ADMIN_SELECT + """
        WHERE b.status IN ('pending', 'active')
        ORDER BY
            CASE WHEN b.status = 'pending'
                 THEN 0 ELSE 1 END,
            CASE WHEN b.booking_date || ' ' ||
                 b.booking_time > ?
                 THEN 0 ELSE 1 END,
            b.booking_date, b.booking_time
        LIMIT 30
    """, (now_text(),))


async def admin_action(booking_id, action):
    if action == "accept":
        sql = """
            UPDATE bookings SET status = 'active'
            WHERE id = ? AND status = 'pending'
            AND booking_date || ' ' || booking_time > ?
        """
        params = (booking_id, now_text())

    elif action == "reject":
        sql = """
            UPDATE bookings SET status = 'rejected'
            WHERE id = ? AND status = 'pending'
        """
        params = (booking_id,)

    elif action == "cancel":
        sql = """
            UPDATE bookings SET status = 'cancelled'
            WHERE id = ? AND status = 'active'
        """
        params = (booking_id,)

    elif action == "complete":
        sql = """
            UPDATE bookings SET status = 'completed'
            WHERE id = ? AND status = 'active'
            AND booking_date || ' ' || booking_time <= ?
        """
        params = (booking_id, now_text())

    else:
        return False

    return await execute(sql, params) == 1


async def save_service(service_id, name, price):
    if service_id == 0:
        return await execute("""
            INSERT INTO services(name, price)
            VALUES (?, ?)
        """, (name, price))

    return await execute("""
        UPDATE services SET name = ?, price = ?
        WHERE id = ?
    """, (name, price, service_id))


async def save_master(master_id, name, experience):
    if master_id == 0:
        return await execute("""
            INSERT INTO masters(name, experience)
            VALUES (?, ?)
        """, (name, experience))

    return await execute("""
        UPDATE masters SET name = ?, experience = ?
        WHERE id = ?
    """, (name, experience, master_id))


async def save_schedule(master_id, weekday, start, end):
    return await execute("""
        INSERT INTO schedule(
            master_id, weekday, start_hour, end_hour
        )
        VALUES (?, ?, ?, ?)
        ON CONFLICT(master_id, weekday) DO UPDATE SET
            start_hour = excluded.start_hour,
            end_hour = excluded.end_hour
    """, (master_id, weekday, start, end))


async def get_schedule():
    return await query("""
        SELECT m.name, s.weekday,
               s.start_hour, s.end_hour
        FROM schedule s
        JOIN masters m ON m.id = s.master_id
        ORDER BY m.name, s.weekday
    """)


async def statistics():
    rows = await query("""
        SELECT COUNT(*),
            COALESCE(SUM(status = 'pending'), 0),
            COALESCE(SUM(status = 'active'), 0),
            COALESCE(SUM(status = 'completed'), 0),
            COALESCE(SUM(status = 'rejected'), 0),
            COALESCE(SUM(status = 'cancelled'), 0)
        FROM bookings
    """)

    return rows[0]


async def pending_reminders():
    now = local_now()

    return await query("""
        SELECT b.id, b.user_id, s.name, m.name,
               b.booking_date, b.booking_time
        FROM bookings b
        JOIN services s ON s.id = b.service_id
        JOIN masters m ON m.id = b.master_id
        WHERE b.status = 'active'
        AND b.reminded = 0
        AND b.booking_date || ' ' || b.booking_time > ?
        AND b.booking_date || ' ' || b.booking_time <= ?
    """, (
        now.strftime("%Y-%m-%d %H:%M"),
        (now + timedelta(hours=1)).strftime("%Y-%m-%d %H:%M")
    ))


async def mark_reminded(booking_id):
    await execute("""
        UPDATE bookings SET reminded = 1
        WHERE id = ?
    """, (booking_id,))
