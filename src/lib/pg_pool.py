#!/usr/bin/env python
# coding:utf-8

"""
ESSENTIAL PROCESS: pg_pool
  Shared PostgreSQL connection pool manager for 08-Squad-Agent.
  Resolves scoped SQL credentials and mTLS (sslmode=verify-full + Fleet CA/leaf certs),
  manages thread-safe pool instances, and provides AutoRepair incident persistence.

DATA FLOW:
  1. Input:   Validated AppConfig and UniLog logger.
  2. Logic:   Resolves timescale_db endpoint, scoped squad_agent credentials, and mTLS paths;
              initializes ThreadedConnectionPool and skips redundant DDL for least-privilege roles.
  3. Output:  Active connection pool singleton instance and incident query/upsert helpers.

KEY PARAMETERS:
  - config:   Shared AppConfig singleton.
  - logger:   UniLog logging engine singleton.
"""

from atexit import register as atexitRegister
from contextlib import contextmanager as contextlibContextmanager, suppress as contextlibSuppress
from os import getenv as osGetenv
from pathlib import Path as pathlibPath
from threading import RLock as threadRLock
from typing import (
    Any as typeAny,
    Dict as typeDict,
    FrozenSet as typeFrozenSet,
    List as typeList,
    Optional as typeOptional,
    Tuple as typeTuple,
)

try:
    from psycopg2 import connect as pgConnect
    from psycopg2.pool import ThreadedConnectionPool as pgThreadedConnectionPool
    HAS_POSTGRES = True
except ImportError:
    pgThreadedConnectionPool = None
    pgConnect = None
    HAS_POSTGRES = False

_pool_instance: typeOptional[typeAny] = None
_pools_by_db: typeDict[str, typeAny] = {}
_pool_lock = threadRLock()

PROTECTED_PRODUCTION_DATABASES: typeFrozenSet[str] = frozenset({"obsidiandb", "maindb"})

KNOWN_TEST_SCHEMAS: typeFrozenSet[str] = frozenset({
    "test_domain_brain",
    "test-domain-brain",
    "test_rag_engine",
    "test_rag_kms_ext",
    "clean-dest-brain",
    "mock-vault",
    "docker-bridge-brain",
    "docker-sandbox-brain",
})

_TEST_SCHEMA_PREFIXES: typeTuple[str, ...] = (
    "test_",
    "test-",
    "mock_",
    "mock-",
    "clean-dest-",
)

_TEST_SCHEMA_SUFFIXES: typeTuple[str, ...] = (
    "-sandbox-brain",
    "_sandbox_brain",
    "_test",
    "-test",
)

# -----------------------------------------------------------------------------------------------


def is_test_or_ephemeral_schema(schema_name: typeOptional[str]) -> bool:
    """Returns True when schema_name belongs to a test, mock, or ephemeral sandbox fixture."""
    if not schema_name:
        return False
    clean = str(schema_name).strip().strip('"').lower()
    if not clean:
        return False
    if clean in KNOWN_TEST_SCHEMAS:
        return True
    return clean.startswith(_TEST_SCHEMA_PREFIXES) or clean.endswith(_TEST_SCHEMA_SUFFIXES)


# -----------------------------------------------------------------------------------------------


def resolve_test_db_name(config: typeAny) -> str:
    """Resolves ecosystem testdb name from capabilities.timescale_db.test_db_name (never obsidiandb/maindb)."""
    raw_data = getattr(config, "data", None)
    caps = raw_data.get("capabilities", {}) if isinstance(raw_data, dict) else (config.get("capabilities", {}) if isinstance(config, dict) else {})
    ts_cap = caps.get("timescale_db", {}) if isinstance(caps, dict) else {}
    raw_name = (
        (ts_cap.get("test_db_name") if isinstance(ts_cap, dict) else None)
        or osGetenv("TEST_DBNAME")
        or "testdb"
    )
    resolved = str(raw_name).strip() or "testdb"
    if resolved.lower() in PROTECTED_PRODUCTION_DATABASES:
        raise ValueError(
            f"Ecosystem testdb Isolation Violation: test_db_name resolved to production database '{resolved}'. "
            "All database tests and test schemas must target 'testdb'."
        )
    return resolved


# -----------------------------------------------------------------------------------------------


def assert_schema_allowed_in_database(*, schema_name: typeOptional[str], db_name: typeOptional[str]) -> None:
    """Cold-path fail-fast guard refusing test/ephemeral schema creation inside obsidiandb or maindb."""
    if not is_test_or_ephemeral_schema(schema_name) or not db_name:
        return
    clean_db = str(db_name).strip().lower()
    if clean_db in PROTECTED_PRODUCTION_DATABASES:
        raise ValueError(
            f"Ecosystem testdb Isolation Violation: Test/ephemeral schema '{schema_name}' "
            f"cannot be initialized in production database '{db_name}'. "
            "Target 'testdb' (capabilities.timescale_db.test_db_name) exclusively."
        )

# -----------------------------------------------------------------------------------------------


def _build_ssl_kwargs(config: typeAny, timescale_db: typeDict[str, typeAny]) -> typeDict[str, str]:
    """Resolves PostgreSQL sslmode and mTLS certificate kwargs from AppConfig."""
    local_cfg = config.data.get("local", {}) if isinstance(getattr(config, "data", None), dict) else {}
    if not isinstance(local_cfg, dict):
        local_cfg = {}
    local_sa = local_cfg.get("squad_agent", {}) if isinstance(local_cfg.get("squad_agent"), dict) else {}
    caps = config.data.get("capabilities", {}) if isinstance(getattr(config, "data", None), dict) else {}
    sa_cap = caps.get("squad_agent", {}) if isinstance(caps.get("squad_agent"), dict) else {}

    sslmode = (
        local_sa.get("sslmode")
        or local_sa.get("ssl_mode")
        or sa_cap.get("sslmode")
        or sa_cap.get("ssl_mode")
        or timescale_db.get("sslmode")
        or timescale_db.get("ssl_mode")
    )
    if not sslmode:
        ssl_cert_raw = timescale_db.get("ssl_cert", "false")
        sslmode = "require" if str(ssl_cert_raw).strip().lower() == "true" else "disable"
    sslmode = str(sslmode).strip()

    kwargs: typeDict[str, str] = {"sslmode": sslmode}
    if sslmode == "disable":
        return kwargs

    local_tls = local_sa.get("tls") if isinstance(local_sa.get("tls"), dict) else None
    if not local_tls and isinstance(local_cfg.get("tls"), dict):
        local_tls = local_cfg.get("tls")
    local_tls = local_tls if isinstance(local_tls, dict) else {}

    root_cert = str(timescale_db.get("ssl_root_cert") or local_tls.get("ca_file") or "").strip()
    client_cert = str(timescale_db.get("ssl_cert_file") or local_tls.get("cert_file") or "").strip()
    client_key = str(timescale_db.get("ssl_key_file") or local_tls.get("key_file") or "").strip()

    if root_cert:
        kwargs["sslrootcert"] = root_cert
    if client_cert:
        kwargs["sslcert"] = client_cert
    if client_key:
        kwargs["sslkey"] = client_key
    return kwargs


# -----------------------------------------------------------------------------------------------


def get_pg_pool(
    *,
    config: typeAny,
    logger: typeAny,
    db_name: typeOptional[str] = None,
) -> typeOptional[typeAny]:
    """
    Retrieves a shared ThreadedConnectionPool instance keyed by target database name,
    lazily initializing it under _pool_lock.
    """
    global _pool_instance
    with _pool_lock:
        if not HAS_POSTGRES:
            logger.warning("SharedPool : psycopg2-binary is not installed in the active environment.")
            return None

        # Retrieve database configurations via standard dynamic address accessor (zero silent fallback)
        try:
            db_addr = config.get_listen_addr("timescale_db")
            host, port_str = db_addr.split(":")
            port = int(port_str)
        except Exception as e:
            logger.warning(f"SharedPool : Failed to resolve capability 'timescale_db' listen address ({e}).")
            return None

        raw_data = config.data if isinstance(getattr(config, "data", None), dict) else {}
        caps = raw_data.get("capabilities", {}) if isinstance(raw_data.get("capabilities"), dict) else {}
        local_cfg = raw_data.get("local", {}) if isinstance(raw_data.get("local"), dict) else {}
        local_sa = local_cfg.get("squad_agent", {}) if isinstance(local_cfg.get("squad_agent"), dict) else {}
        sa_cap = caps.get("squad_agent", {}) if isinstance(caps.get("squad_agent"), dict) else {}
        rag_cap = caps.get("rag_engine", {}) if isinstance(caps.get("rag_engine"), dict) else {}
        wd_cap = caps.get("watchdog_agent", {}) if isinstance(caps.get("watchdog_agent"), dict) else {}
        timescale_db = caps.get("timescale_db", {}) if isinstance(caps.get("timescale_db"), dict) else {}

        user = local_sa.get("db_user") or local_sa.get("user") or sa_cap.get("db_user") or timescale_db.get("user")
        password = local_sa.get("db_password") or local_sa.get("password") or sa_cap.get("db_password") or timescale_db.get("password")
        if not user or not password:
            logger.warning("SharedPool : Missing required database credentials in capability 'timescale_db'.")
            return None
        resolved_db_name = (
            db_name
            or local_sa.get("db_name")
            or sa_cap.get("db_name")
            or rag_cap.get("db_name")
            or wd_cap.get("db_name")
            or timescale_db.get("db_name")
        )
        if not resolved_db_name:
            logger.warning("SharedPool : Missing required 'db_name' in squad_agent / rag_engine / timescale_db config.")
            return None
        resolved_db_name = str(resolved_db_name).strip()

        pool_key = f"{host}:{port}/{resolved_db_name}@{user}"
        existing_pool = _pools_by_db.get(pool_key)
        if existing_pool is not None:
            return existing_pool

        # Decrypt password via validated AppConfig decryptor
        try:
            password = config.decrypt_secret(password)
        except Exception as e:
            logger.warning(f"SharedPool : Decrypting password failed: {e}")

        ssl_kwargs = _build_ssl_kwargs(config, timescale_db)
        logger.info(
            f"SharedPool : Connecting to {host}:{port} (database={resolved_db_name}, user={user}, sslmode={ssl_kwargs['sslmode']})"
        )

        # Ensure database exists dynamically (gracefully bypassed for least-privilege roles without postgres DB access)
        try:
            conn_postgres = pgConnect(
                host=host,
                port=port,
                dbname="postgres",
                user=user,
                password=password,
                connect_timeout=3,
                **ssl_kwargs,
            )
            conn_postgres.autocommit = True
            with conn_postgres.cursor() as cursor:
                cursor.execute("SELECT 1 FROM pg_database WHERE datname = %s", (resolved_db_name,))
                if not cursor.fetchone():
                    logger.info(f"SharedPool : Database '{resolved_db_name}' not found. Creating dynamically...")
                    cursor.execute(f'CREATE DATABASE "{resolved_db_name}"')
            conn_postgres.close()
        except Exception as e:
            logger.warning(f"SharedPool : Database check/creation skipped: {e}")

        # Initialize connection pool
        try:
            pool = pgThreadedConnectionPool(
                minconn=1,
                maxconn=10,
                host=host,
                port=port,
                dbname=resolved_db_name,
                user=user,
                password=password,
                connect_timeout=5,
                **ssl_kwargs,
            )
            _pools_by_db[pool_key] = pool
            _pool_instance = pool
            atexitRegister(close_pg_pool)
            return pool
        except Exception as e:
            logger.error(f"SharedPool : Failed to initialize ThreadedConnectionPool: {e}")
            return None


# -----------------------------------------------------------------------------------------------


def close_pg_pool() -> None:
    """Closes all active connections across all pools on shutdown."""
    global _pool_instance
    with _pool_lock:
        pools = list(_pools_by_db.values())
        if _pool_instance is not None and _pool_instance not in pools:
            pools.append(_pool_instance)
        _pools_by_db.clear()
        _pool_instance = None
        for pool in pools:
            try:
                pool.closeall()
            except Exception as close_err:
                _ = close_err


# -----------------------------------------------------------------------------------------------


def resolve_schema_name(script_file: str) -> str:
    """
    Dynamically resolves the schema name by tracing the executing script file path.
    Walks up the path hierarchy to find the repository root directory name.
    """
    path = pathlibPath(script_file).resolve()
    target_repos = ["08-Squad-Agent", "01-Strategic-Nexus", "09-RAG-Engine", "watchdog-agent"]
    for parent in [path] + list(path.parents):
        if parent.name in target_repos:
            return parent.name
    return path.parent.name


# -----------------------------------------------------------------------------------------------

FLEET_ERROR_DDL = """CREATE SCHEMA IF NOT EXISTS watchdog_agent;

CREATE TABLE IF NOT EXISTS watchdog_agent.fleet_error_logs (
    timestamp     TIMESTAMPTZ NOT NULL,
    brain_id      VARCHAR(64) NOT NULL,
    hostname      VARCHAR(64) NOT NULL,
    service_name  VARCHAR(64) NOT NULL,
    logger_name   VARCHAR(64) NOT NULL,
    level         SMALLINT NOT NULL,
    level_str     VARCHAR(16) NOT NULL,
    filename      VARCHAR(256),
    function_name VARCHAR(128),
    line_number   VARCHAR(16),
    message       TEXT NOT NULL,
    stack_trace   TEXT,
    event_hash    CHAR(64) NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (timestamp, event_hash)
);

CREATE TABLE IF NOT EXISTS watchdog_agent.fleet_incidents (
    incident_id         VARCHAR(128) PRIMARY KEY,
    brain_id            VARCHAR(64) NOT NULL,
    event_hash          TEXT UNIQUE,
    service_name        VARCHAR(64) NOT NULL,
    hostname            VARCHAR(64) NOT NULL DEFAULT '',
    fingerprint         CHAR(64) DEFAULT '',
    tier                SMALLINT NOT NULL DEFAULT 1,
    status              VARCHAR(32) NOT NULL DEFAULT 'OPEN',
    level               SMALLINT NOT NULL DEFAULT 10,
    level_str           VARCHAR(16) NOT NULL DEFAULT 'ERROR',
    filename            VARCHAR(256) DEFAULT '',
    function_name       VARCHAR(128) DEFAULT '',
    line_number         VARCHAR(16) DEFAULT '',
    message             TEXT NOT NULL DEFAULT '',
    error_message       TEXT DEFAULT '',
    stack_trace         TEXT DEFAULT '',
    occurrence_count    INTEGER NOT NULL DEFAULT 1,
    root_cause          TEXT DEFAULT '',
    proposed_patch      TEXT DEFAULT '',
    target_relpath      VARCHAR(512) DEFAULT '',
    verification_output TEXT DEFAULT '',
    action_taken        TEXT DEFAULT '',
    commit_hash         VARCHAR(64) DEFAULT '',
    first_seen_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_seen_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_fleet_incidents_brain_status
    ON watchdog_agent.fleet_incidents (brain_id, status, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_fleet_incidents_status_time
    ON watchdog_agent.fleet_incidents (status, last_seen_at DESC);"""


@contextlibContextmanager
def _borrow_conn(pg_pool: typeAny, *, commit: bool = False):
    """Borrows a connection from pg_pool, rolling back cleanly on failure."""
    conn = pg_pool.getconn()
    try:
        yield conn
        if commit:
            conn.commit()
    except Exception:
        with contextlibSuppress(Exception):
            conn.rollback()
        raise
    finally:
        pg_pool.putconn(conn)


# -----------------------------------------------------------------------------------------------


def ensure_fleet_error_schema(pg_pool: typeAny, logger: typeAny) -> bool:
    """Ensures Option B schema 'watchdog_agent' and triage tables exist without requiring superuser DDL if pre-created."""
    if not pg_pool:
        return False
    try:
        with _borrow_conn(pg_pool) as conn:
            with conn.cursor() as cursor:
                cursor.execute("SELECT to_regclass('watchdog_agent.fleet_incidents')")
                row = cursor.fetchone()
                if row and row[0]:
                    return True
        with _borrow_conn(pg_pool, commit=True) as conn:
            with conn.cursor() as cursor:
                cursor.execute(FLEET_ERROR_DDL)
        return True
    except Exception as e:
        logger.warning(f"SharedPool : Could not verify watchdog_agent schema ({e}).")
        return False


# -----------------------------------------------------------------------------------------------


def query_recent_fleet_errors(
    pg_pool: typeAny,
    logger: typeAny,
    *,
    brain_id: str,
    service_name: str,
    limit: int = 10,
) -> typeList[typeDict[str, typeAny]]:
    """Fetches recent ERROR/CRITICAL entries for a service partitioned by brain_id."""
    if not pg_pool:
        return []
    try:
        with _borrow_conn(pg_pool) as conn:
            with conn.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT timestamp, hostname, level_str, filename, function_name, line_number, message, stack_trace, event_hash
                    FROM watchdog_agent.fleet_error_logs
                    WHERE brain_id = %s AND service_name = %s
                    ORDER BY timestamp DESC
                    LIMIT %s
                    """,
                    (brain_id, service_name, limit),
                )
                rows = cursor.fetchall()
        return [
            {
                "timestamp": r[0].isoformat() if r[0] else "",
                "hostname": r[1] or "",
                "level_str": r[2] or "",
                "filename": r[3] or "",
                "function_name": r[4] or "",
                "line_number": r[5] or "",
                "message": r[6] or "",
                "stack_trace": r[7] or "",
                "event_hash": r[8] or "",
            }
            for r in rows
        ]
    except Exception as e:
        logger.warning(f"SharedPool : Failed querying fleet_error_logs ({e}).")
        return []


# -----------------------------------------------------------------------------------------------


def upsert_fleet_incident(pg_pool: typeAny, logger: typeAny, record: typeDict[str, typeAny]) -> bool:
    """Persists or updates an AutoRepair triage incident record in PostgreSQL."""
    if not pg_pool:
        return False
    try:
        with _borrow_conn(pg_pool, commit=True) as conn:
            with conn.cursor() as cursor:
                cursor.execute(
                    """
                    INSERT INTO watchdog_agent.fleet_incidents (
                        incident_id, brain_id, event_hash, service_name, hostname, level_str,
                        tier, status, filename, line_number, message, root_cause, proposed_patch,
                        target_relpath, verification_output, action_taken, occurrence_count, updated_at
                    ) VALUES (
                        %s, %s, %s, %s, %s, %s,
                        %s, %s, %s, %s, %s, %s, %s,
                        %s, %s, %s, %s, NOW()
                    )
                    ON CONFLICT (incident_id) DO UPDATE SET
                        tier = EXCLUDED.tier,
                        status = EXCLUDED.status,
                        root_cause = EXCLUDED.root_cause,
                        proposed_patch = EXCLUDED.proposed_patch,
                        target_relpath = EXCLUDED.target_relpath,
                        verification_output = EXCLUDED.verification_output,
                        action_taken = EXCLUDED.action_taken,
                        occurrence_count = EXCLUDED.occurrence_count,
                        updated_at = NOW()
                    """,
                    (
                        record.get("incident_id", ""),
                        record.get("brain_id", "obsidian-brain"),
                        record.get("event_hash", ""),
                        record.get("service_name", ""),
                        record.get("hostname", ""),
                        record.get("level_str", "ERROR"),
                        int(record.get("tier", 4)),
                        record.get("status", "AWAITING_APPROVAL"),
                        record.get("filename", ""),
                        record.get("line_number", ""),
                        record.get("message", ""),
                        record.get("root_cause", ""),
                        record.get("proposed_patch", ""),
                        record.get("target_relpath", ""),
                        record.get("verification_output", ""),
                        record.get("action_taken", ""),
                        int(record.get("occurrence_count", 1)),
                    ),
                )
        return True
    except Exception as e:
        logger.warning(f"SharedPool : Failed upserting fleet_incident ({e}).")
        return False


# -----------------------------------------------------------------------------------------------


def list_fleet_incidents(
    pg_pool: typeAny,
    logger: typeAny,
    *,
    brain_id: typeOptional[str] = None,
    limit: int = 50,
) -> typeList[typeDict[str, typeAny]]:
    """Lists recent triaged fleet incidents ordered by latest update."""
    if not pg_pool:
        return []
    where_clause = "WHERE brain_id = %s " if brain_id else ""
    params = (brain_id, limit) if brain_id else (limit,)
    try:
        with _borrow_conn(pg_pool) as conn:
            with conn.cursor() as cursor:
                cursor.execute(
                    f"""
                    SELECT incident_id, brain_id, event_hash, service_name, hostname, level_str,
                           tier, status, filename, line_number, message, root_cause, proposed_patch,
                           target_relpath, verification_output, action_taken, occurrence_count,
                           created_at, updated_at
                    FROM watchdog_agent.fleet_incidents
                    {where_clause}ORDER BY updated_at DESC
                    LIMIT %s
                    """,
                    params,
                )
                rows = cursor.fetchall()
        return [
            {
                "incident_id": r[0],
                "brain_id": r[1],
                "event_hash": r[2],
                "service_name": r[3],
                "hostname": r[4],
                "level_str": r[5],
                "tier": r[6],
                "status": r[7],
                "filename": r[8],
                "line_number": r[9],
                "message": r[10],
                "root_cause": r[11],
                "proposed_patch": r[12],
                "target_relpath": r[13],
                "verification_output": r[14],
                "action_taken": r[15],
                "occurrence_count": r[16],
                "created_at": r[17].isoformat() if r[17] else "",
                "updated_at": r[18].isoformat() if r[18] else "",
            }
            for r in rows
        ]
    except Exception as e:
        logger.warning(f"SharedPool : Failed listing fleet_incidents ({e}).")
        return []
