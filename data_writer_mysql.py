#!/usr/bin/env python3
import hashlib
import json
import logging
import os
import secrets
import signal
import socket
import string
import sys
import time
from datetime import datetime, timezone
try:
    from faker import Faker
    fake = Faker()
except ImportError:
    class FakeFallback:
        def first_name(self): return "User"
        def last_name(self): return "Test"
        def email(self): return "user.test@example.com"
        def postcode(self): return "10001"
        def city(self): return "City"
        def country(self): return "Country"
        def date_of_birth(self): return "1990-01-01"
        def latitude(self): return "40.7128"
        def longitude(self): return "-74.0060"
    fake = FakeFallback()
import mysql.connector
from mysql.connector import errorcode

# ─────────────────────────────────────────────
# Logging Setup
# ─────────────────────────────────────────────
LOG_LEVEL = os.environ.get("LOG_LEVEL", "INFO").upper()
logging.basicConfig(
    format="%(asctime)s - [%(levelname)s] - [%(threadName)s] - %(message)s",
    level=getattr(logging, LOG_LEVEL, logging.INFO),
    stream=sys.stdout,
)
logger = logging.getLogger("mysql-rdr-writer")

# ─────────────────────────────────────────────
# Configuration
# ─────────────────────────────────────────────
DB_USER = os.environ.get("MYSQL_DB_USER", "root")
DB_PASSWORD = os.environ.get("MYSQL_DB_PASSWORD", "")
DB_HOST = os.environ.get("MYSQL_DB_HOST", "localhost")
DB_PORT = int(os.environ.get("MYSQL_DB_PORT", 3306))
DB_NAME = os.environ.get("MYSQL_DB_NAME", "mydatabase")
DB_TABLE_NAME = os.environ.get("MYSQL_DB_TABLE_NAME", "WORKLOAD")

WRITE_INTERVAL_SEC = float(os.environ.get("WRITE_INTERVAL_SEC", "2.0"))
VERIFY_INTERVAL_SEC = float(os.environ.get("VERIFY_INTERVAL_SEC", "30.0"))
ENABLE_VERIFICATION = os.environ.get("ENABLE_VERIFICATION", "true").lower() in ("true", "1", "yes")

stop_requested = False


# ─────────────────────────────────────────────
# Signal Handling (Graceful Shutdown)
# ─────────────────────────────────────────────
def handle_termination(signum, frame):
    global stop_requested
    sig_name = signal.Signals(signum).name
    logger.info(f"🛑 Received termination signal {sig_name} ({signum}). Initiating graceful shutdown...")
    stop_requested = True


signal.signal(signal.SIGTERM, handle_termination)
signal.signal(signal.SIGINT, handle_termination)


# ─────────────────────────────────────────────
# Connection Management
# ─────────────────────────────────────────────
def get_db_connection(database=None, connect_timeout=5):
    """Establishes and returns a fresh MySQL connection."""
    config = {
        "host": DB_HOST,
        "port": DB_PORT,
        "user": DB_USER,
        "password": DB_PASSWORD,
        "connection_timeout": connect_timeout,
        "autocommit": False,
        "charset": "utf8mb4",
    }
    if database:
        config["database"] = database
    return mysql.connector.connect(**config)


def init_database_and_table():
    """Idempotently initializes the database and workload table schema."""
    logger.info(f"Connecting to MySQL host={DB_HOST}:{DB_PORT} to ensure database '{DB_NAME}' exists...")
    while not stop_requested:
        try:
            conn = get_db_connection(database=None)
            cursor = conn.cursor()
            cursor.execute(f"CREATE DATABASE IF NOT EXISTS `{DB_NAME}` DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci")
            conn.commit()
            cursor.close()
            conn.close()
            logger.info(f"✅ Database '{DB_NAME}' is ready.")
            break
        except mysql.connector.Error as err:
            logger.warning(f"[AVAILABILITY] Waiting for MySQL database initialization: {err}. Retrying in 3s...")
            time.sleep(3)

    while not stop_requested:
        try:
            conn = get_db_connection(database=DB_NAME)
            cursor = conn.cursor()
            create_table_sql = f"""
            CREATE TABLE IF NOT EXISTS `{DB_TABLE_NAME}` (
                seq_id BIGINT NOT NULL PRIMARY KEY,
                client_timestamp VARCHAR(35) NOT NULL,
                checksum CHAR(64) NOT NULL,
                data LONGTEXT NOT NULL,
                host VARCHAR(255) NOT NULL,
                first_name VARCHAR(100) NOT NULL,
                last_name VARCHAR(100) NOT NULL,
                email VARCHAR(150) NOT NULL,
                zipcode VARCHAR(30) NOT NULL,
                city VARCHAR(100) NOT NULL,
                country VARCHAR(100) NOT NULL,
                birthdate VARCHAR(30) NOT NULL,
                latitude VARCHAR(50) NOT NULL,
                longitude VARCHAR(50) NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                INDEX idx_created_at (created_at)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
            """
            cursor.execute(create_table_sql)
            conn.commit()
            cursor.close()
            conn.close()
            logger.info(f"✅ Table '{DB_TABLE_NAME}' schema verified with seq_id and SHA-256 checksum.")
            break
        except mysql.connector.Error as err:
            logger.warning(f"[AVAILABILITY] Waiting for MySQL table creation: {err}. Retrying in 3s...")
            time.sleep(3)


def get_latest_sequence_id():
    """Fetches the highest sequence ID stored to guarantee monotonic progression across restarts."""
    try:
        conn = get_db_connection(database=DB_NAME)
        cursor = conn.cursor()
        cursor.execute(f"SELECT COALESCE(MAX(seq_id), 0) FROM `{DB_TABLE_NAME}`")
        result = cursor.fetchone()
        cursor.close()
        conn.close()
        if result and result[0] is not None:
            return int(result[0])
        return 0
    except Exception as e:
        logger.warning(f"Could not retrieve latest sequence ID: {e}. Starting sequence from 0.")
        return 0


# ─────────────────────────────────────────────
# Data Generation & Checksum
# ─────────────────────────────────────────────
def generate_workload_record(seq_id):
    """Generates a structured record with a deterministic SHA-256 checksum."""
    now_utc = datetime.now(timezone.utc).isoformat()
    random_payload = "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(32))
    host_name = socket.gethostname()

    record_fields = {
        "seq_id": seq_id,
        "client_timestamp": now_utc,
        "data": random_payload,
        "host": host_name,
        "first_name": fake.first_name(),
        "last_name": fake.last_name(),
        "email": fake.email(),
        "zipcode": str(fake.postcode()),
        "city": fake.city(),
        "country": fake.country(),
        "birthdate": str(fake.date_of_birth()),
        "latitude": str(fake.latitude()),
        "longitude": str(fake.longitude()),
    }

    # Deterministic string representation for SHA-256 hash
    hash_str = (
        f"{record_fields['seq_id']}|{record_fields['client_timestamp']}|{record_fields['data']}|"
        f"{record_fields['host']}|{record_fields['first_name']}|{record_fields['last_name']}|"
        f"{record_fields['email']}|{record_fields['zipcode']}|{record_fields['city']}|"
        f"{record_fields['country']}|{record_fields['birthdate']}|{record_fields['latitude']}|{record_fields['longitude']}"
    )
    checksum = hashlib.sha256(hash_str.encode("utf-8")).hexdigest()
    record_fields["checksum"] = checksum
    return record_fields


# ─────────────────────────────────────────────
# Integrity & Data Loss Verification Routine
# ─────────────────────────────────────────────
def verify_integrity(conn):
    """
    Checks recent rows for:
    1. Data corruption (recomputes SHA-256 checksums).
    2. Data loss / sequence gaps.
    """
    try:
        cursor = conn.cursor(dictionary=True)
        cursor.execute(
            f"""
            SELECT seq_id, client_timestamp, checksum, data, host,
                   first_name, last_name, email, zipcode, city, country,
                   birthdate, latitude, longitude
            FROM `{DB_TABLE_NAME}`
            ORDER BY seq_id DESC
            LIMIT 100
            """
        )
        rows = cursor.fetchall()
        cursor.close()

        if not rows:
            return

        corrupted_count = 0
        for r in rows:
            expected_hash_str = (
                f"{r['seq_id']}|{r['client_timestamp']}|{r['data']}|"
                f"{r['host']}|{r['first_name']}|{r['last_name']}|"
                f"{r['email']}|{r['zipcode']}|{r['city']}|"
                f"{r['country']}|{r['birthdate']}|{r['latitude']}|{r['longitude']}"
            )
            calculated_checksum = hashlib.sha256(expected_hash_str.encode("utf-8")).hexdigest()
            if calculated_checksum != r["checksum"]:
                corrupted_count += 1
                logger.error(
                    f"[DATA-CORRUPTION] ❌ Checksum mismatch at seq_id={r['seq_id']}! "
                    f"Stored={r['checksum']} != Calculated={calculated_checksum}"
                )

        if corrupted_count == 0:
            logger.info(f"[CORRUPTION-CHECK] ✅ Verified {len(rows)} recent records. 0 corrupted (SHA-256 matched).")

        # Gap detection across the verified window
        seq_ids = sorted([r["seq_id"] for r in rows])
        missing_seqs = []
        for i in range(len(seq_ids) - 1):
            if seq_ids[i + 1] != seq_ids[i] + 1:
                missing_seqs.extend(range(seq_ids[i] + 1, seq_ids[i + 1]))

        if missing_seqs:
            logger.warning(
                f"[DATA-LOSS] ⚠️ Detected {len(missing_seqs)} missing sequence ID(s) in window [{seq_ids[0]}..{seq_ids[-1]}]: "
                f"{missing_seqs[:10]}{'...' if len(missing_seqs) > 10 else ''}"
            )
        else:
            logger.info(
                f"[DATA-LOSS-CHECK] ✅ Sequences [{seq_ids[0]}..{seq_ids[-1]}] are continuous with 0 gaps."
            )

    except Exception as e:
        logger.warning(f"Integrity check skipped due to error: {e}")


# ─────────────────────────────────────────────
# Main Workload Loop with RPO/RTO Tracking
# ─────────────────────────────────────────────
def run_workload():
    init_database_and_table()

    seq_id = get_latest_sequence_id()
    logger.info(f"Starting write workload from seq_id={seq_id + 1}")

    conn = None
    outage_start = None
    last_successful_write_time = None
    last_verified_time = time.time()

    insert_sql = f"""
    INSERT INTO `{DB_TABLE_NAME}` (
        seq_id, client_timestamp, checksum, data, host,
        first_name, last_name, email, zipcode, city, country,
        birthdate, latitude, longitude
    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
    """

    while not stop_requested:
        # Reconnection loop
        if conn is None or not conn.is_connected():
            try:
                conn = get_db_connection(database=DB_NAME, connect_timeout=3)
            except Exception as e:
                if outage_start is None:
                    outage_start = datetime.now(timezone.utc)
                    logger.warning(
                        f"[RTO-OUTAGE-START] ⚠️ MySQL connection lost at {outage_start.isoformat()}: {e}"
                    )
                time.sleep(min(WRITE_INTERVAL_SEC, 3.0))
                continue

        # Execute write
        seq_id += 1
        record = generate_workload_record(seq_id)
        val = (
            record["seq_id"],
            record["client_timestamp"],
            record["checksum"],
            record["data"],
            record["host"],
            record["first_name"],
            record["last_name"],
            record["email"],
            record["zipcode"],
            record["city"],
            record["country"],
            record["birthdate"],
            record["latitude"],
            record["longitude"],
        )

        try:
            start_t = time.perf_counter()
            cursor = conn.cursor()
            cursor.execute(insert_sql, val)
            conn.commit()
            cursor.close()
            latency_ms = (time.perf_counter() - start_t) * 1000.0

            write_success_time = datetime.now(timezone.utc)

            # Check if recovering from an outage
            if outage_start is not None:
                recovery_time = write_success_time
                rto_seconds = (recovery_time - outage_start).total_seconds()
                rpo_seconds = (
                    (recovery_time - last_successful_write_time).total_seconds()
                    if last_successful_write_time
                    else 0.0
                )
                logger.info(
                    f"[RTO] ✅ RECOVERED from outage at {recovery_time.isoformat()} | "
                    f"RTO={rto_seconds:.2f}s | Elapsed RPO-Window={rpo_seconds:.2f}s"
                )
                outage_start = None

            last_successful_write_time = write_success_time

            logger.info(
                f"[RPO-WRITE-SUCCESS] seq_id={record['seq_id']} | "
                f"timestamp={record['client_timestamp']} | "
                f"checksum={record['checksum'][:16]}... | "
                f"latency={latency_ms:.2f}ms | "
                f"user={record['first_name']} {record['last_name']} ({record['email']})"
            )

            # Periodic integrity verification
            if ENABLE_VERIFICATION and (time.time() - last_verified_time >= VERIFY_INTERVAL_SEC):
                verify_integrity(conn)
                last_verified_time = time.time()

            time.sleep(WRITE_INTERVAL_SEC)

        except (mysql.connector.Error, Exception) as err:
            # Rollback sequence ID so next attempt retries the same sequence
            seq_id -= 1
            if outage_start is None:
                outage_start = datetime.now(timezone.utc)
                logger.warning(
                    f"[RTO-OUTAGE-START] ⚠️ Write failed at {outage_start.isoformat()}: {err}"
                )
            else:
                logger.warning(f"[AVAILABILITY] Write attempt failed during outage: {err}")

            try:
                if conn:
                    conn.close()
            except Exception:
                pass
            conn = None
            time.sleep(min(WRITE_INTERVAL_SEC, 3.0))

    # Graceful shutdown
    if conn:
        try:
            conn.close()
        except Exception:
            pass
    logger.info(
        f"🛑 MySQL Data Writer stopped cleanly. Last acknowledged seq_id={seq_id}, "
        f"last_write_utc={last_successful_write_time.isoformat() if last_successful_write_time else 'N/A'}"
    )


if __name__ == "__main__":
    run_workload()
