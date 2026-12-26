#!/usr/bin/env python
# coding:utf-8

"""
ESSENTIAL PROCESS:
Persistent PostgreSQL short-term memory store saving conversation turns and squad chat logs
with strict schema and brain_id partition isolation.

DATA FLOW:
1. Initializes schema-scoped conversation_turns and squad_chat_logs tables on construction.
2. Persists and queries chronological message turns filtered by session_id and brain_id.
3. Supports deterministic session and brain-level purge operations.

KEY PARAMETERS:
- pg_pool: PostgreSQL connection pool.
- schema: Tenant database schema name.
- brain_id: Partition key isolating conversation state across domain brains.
"""

from json import dumps as jsonDumps, loads as jsonLoads
from typing import Any as typingAny, Dict as typingDict, List as typingList, Optional as typingOptional

from microservice_toolbox.logger import ensure_safe_logger as toolboxSafeLogger
from src.interfaces import MemoryStore
from src.lib.pg_pool import assert_schema_allowed_in_database

# -----------------------------------------------------------------------------------------------

class PostgresMemoryStore(MemoryStore):
    """Persistent short-term memory store isolated by schema and brain_id."""

    def __init__(
        self,
        *,
        config: typingAny,
        logger: typingAny,
        pg_pool: typingAny,
        schema: str,
        brain_id: typingOptional[str] = None,
        name: typingOptional[str] = None,
    ):
        self.config = config
        self.logger = toolboxSafeLogger(logger)
        self.pool = pg_pool
        self.schema = schema
        get_cap = getattr(self.config, "get_capability", None)
        cap = get_cap("squad_agent") if callable(get_cap) else {}
        cfg_brain_id = cap.get("target_brain_id") if isinstance(cap, dict) else None
        self.brain_id = brain_id or cfg_brain_id or "obsidian-brain"
        self.Name = name or self.__class__.__name__
        self._init_db()

    # -----------------------------------------------------------------------------------------------

    def _init_db(self) -> None:
        """Declares and builds the conversation_turns table if not already present."""
        pool_kwargs = getattr(self.pool, "_kwargs", None)
        target_db = pool_kwargs.get("dbname") if isinstance(pool_kwargs, dict) else None
        if not target_db:
            raw_data = getattr(self.config, "data", None)
            caps = raw_data.get("capabilities", {}) if isinstance(raw_data, dict) else {}
            if isinstance(caps, dict):
                target_db = (
                    (caps.get("squad_agent") or {}).get("db_name")
                    or (caps.get("rag_engine") or {}).get("db_name")
                    or (caps.get("timescale_db") or {}).get("db_name")
                )
        assert_schema_allowed_in_database(schema_name=self.schema, db_name=target_db)
        conn = self.pool.getconn()
        try:
            with conn.cursor() as cursor:
                cursor.execute('CREATE SCHEMA IF NOT EXISTS "{0}"'.format(self.schema))
                cursor.execute('SET search_path TO "{0}", public'.format(self.schema))
                cursor.execute("""
                    CREATE TABLE IF NOT EXISTS conversation_turns (
                        id SERIAL PRIMARY KEY,
                        session_id VARCHAR(255) NOT NULL,
                        role VARCHAR(50) NOT NULL,
                        content TEXT NOT NULL,
                        metadata JSONB,
                        brain_id VARCHAR(100) NOT NULL DEFAULT 'obsidian-brain',
                        created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
                    )
                """)
                cursor.execute("ALTER TABLE conversation_turns ADD COLUMN IF NOT EXISTS brain_id VARCHAR(100)")
                cursor.execute("UPDATE conversation_turns SET brain_id = 'obsidian-brain' WHERE brain_id IS NULL")
                cursor.execute("CREATE INDEX IF NOT EXISTS conv_turns_brain_idx ON conversation_turns (brain_id)")
                cursor.execute("""
                    CREATE TABLE IF NOT EXISTS squad_chat_logs (
                        id SERIAL PRIMARY KEY,
                        session_id VARCHAR(255) NOT NULL,
                        sender VARCHAR(100) NOT NULL,
                        content TEXT NOT NULL,
                        tool_calls JSONB,
                        brain_id VARCHAR(100) NOT NULL DEFAULT 'obsidian-brain',
                        created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
                    )
                """)
                cursor.execute("ALTER TABLE squad_chat_logs ADD COLUMN IF NOT EXISTS brain_id VARCHAR(100)")
                cursor.execute("UPDATE squad_chat_logs SET brain_id = 'obsidian-brain' WHERE brain_id IS NULL")
            conn.commit()
            self.logger.info("{0} : Initialised database schema '{1}' (brain_id: {2})".format(self.Name, self.schema, self.brain_id))
        except Exception as e:
            self.logger.error("{0} : Error initialising database table: {1}".format(self.Name, e))
            raise
        finally:
            self.pool.putconn(conn)

    # -----------------------------------------------------------------------------------------------

    def add(self, message: typingDict[str, typingAny], session_id: typingOptional[str] = None) -> None:
        """Persists a new message turn to the database."""
        session_id = session_id or "default_session"
        conn = self.pool.getconn()
        try:
            with conn.cursor() as cursor:
                cursor.execute('SET search_path TO "{0}", public'.format(self.schema))
                cursor.execute(
                    "INSERT INTO conversation_turns (session_id, role, content, metadata, brain_id) VALUES (%s, %s, %s, %s, %s)",
                    (session_id, message["role"], message["content"], jsonDumps(message.get("metadata", {})), self.brain_id),
                )
            conn.commit()
            self.logger.info("{0} : Added message turn for session '{1}' (brain: {2})".format(self.Name, session_id, self.brain_id))
        except Exception as e:
            self.logger.error("{0} : Error writing turn to postgres: {1}".format(self.Name, e))
        finally:
            self.pool.putconn(conn)

    # -----------------------------------------------------------------------------------------------

    def retrieve(self, query: str, session_id: typingOptional[str] = None, limit: int = 10) -> typingList[typingDict[str, typingAny]]:
        """Retrieves and returns the last limit conversation turns strictly isolated by session_id and brain_id."""
        session_id = session_id or "default_session"
        conn = self.pool.getconn()
        try:
            with conn.cursor() as cursor:
                cursor.execute('SET search_path TO "{0}", public'.format(self.schema))
                cursor.execute(
                    "SELECT role, content, metadata FROM conversation_turns WHERE session_id = %s AND brain_id = %s ORDER BY created_at DESC LIMIT %s",
                    (session_id, self.brain_id, limit),
                )
                rows = cursor.fetchall()
                turns = []
                for r in reversed(rows):
                    meta = r[2] if isinstance(r[2], dict) else (jsonLoads(r[2]) if r[2] else {})
                    turns.append({"role": r[0], "content": r[1], "metadata": meta})
                return turns
        except Exception as e:
            self.logger.error("{0} : Error retrieving memory from postgres: {1}".format(self.Name, e))
            return []
        finally:
            self.pool.putconn(conn)

    # -----------------------------------------------------------------------------------------------

    def delete_by_brain(self, brain_id: str) -> int:
        """Purges conversation turns and chat logs for a brain partition, ensuring zero state pollution."""
        if not brain_id:
            return 0
        conn = self.pool.getconn()
        try:
            with conn.cursor() as cursor:
                cursor.execute('SET search_path TO "{0}", public'.format(self.schema))
                cursor.execute("DELETE FROM conversation_turns WHERE brain_id = %s", (brain_id,))
                count_turns = cursor.rowcount
                cursor.execute("DELETE FROM squad_chat_logs WHERE brain_id = %s", (brain_id,))
                count_logs = cursor.rowcount
            conn.commit()
            total = count_turns + count_logs
            self.logger.info(f"{self.Name} : Cleanly purged {total} conversational records for brain '{brain_id}'")
            return total
        except Exception as e:
            self.logger.error(f"{self.Name} : Error purging conversation records for brain '{brain_id}': {e}")
            return 0
        finally:
            self.pool.putconn(conn)

    # -----------------------------------------------------------------------------------------------

    def clear(self, session_id: typingOptional[str] = None) -> None:
        """Purges conversation history for the specified session strictly within this brain partition."""
        session_id = session_id or "default_session"
        conn = self.pool.getconn()
        try:
            with conn.cursor() as cursor:
                cursor.execute('SET search_path TO "{0}", public'.format(self.schema))
                cursor.execute(
                    "DELETE FROM conversation_turns WHERE session_id = %s AND brain_id = %s",
                    (session_id, self.brain_id),
                )
            conn.commit()
            self.logger.info("{0} : Cleared memory session '{1}' (brain: {2})".format(self.Name, session_id, self.brain_id))
        except Exception as e:
            self.logger.error("{0} : Error clearing memory from postgres: {1}".format(self.Name, e))
        finally:
            self.pool.putconn(conn)
