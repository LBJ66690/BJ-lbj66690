from datetime import datetime, timezone
from uuid import uuid4


DATABASE_NAME = "travel.sqlite3"
SCHEMA_VERSION = 4


def migrate(repository):
    with repository.transaction() as connection:
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        if version == SCHEMA_VERSION:
            return
        if version not in {0, 1, 2, 3}:
            raise ValueError(f"Unsupported database schema version: {version}")
        if version == 0:
            connection.execute(
                """
                CREATE TABLE conversations (
                    id TEXT PRIMARY KEY,
                    owner_id TEXT NOT NULL REFERENCES accounts(owner_id),
                    title TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            connection.execute(
                "CREATE INDEX idx_conversations_owner_id ON conversations(owner_id)"
            )
        from .agent_storage import migrate_chat, migrate_memory, migrate_choices
        if version < 2:
            migrate_chat(connection)
        if version < 3:
            migrate_memory(connection)
        migrate_choices(connection)
        connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")


def account(repository, owner_id):
    with repository.connection() as connection:
        row = connection.execute(
            "SELECT owner_id, username FROM accounts WHERE owner_id = ?",
            (owner_id,),
        ).fetchone()
    return dict(row) if row is not None else None


def create_conversation(repository, owner_id, title):
    conversation = {
        "id": str(uuid4()),
        "owner_id": owner_id,
        "title": title,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    with repository.transaction() as connection:
        connection.execute(
            """
            INSERT INTO conversations (id, owner_id, title, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (
                conversation["id"],
                conversation["owner_id"],
                conversation["title"],
                conversation["created_at"],
            ),
        )
    return conversation


def list_conversations(repository, owner_id, limit=20, cursor=None):
    with repository.connection() as connection:
        cursor_row = None
        if cursor is not None:
            cursor_row = connection.execute(
                """
                SELECT id, created_at
                FROM conversations
                WHERE owner_id = ? AND id = ? AND deleted_at IS NULL
                """,
                (owner_id, cursor),
            ).fetchone()
            if cursor_row is None:
                raise ValueError("invalid cursor")
        if cursor_row is None:
            rows = connection.execute(
                """
                SELECT id, owner_id, title, created_at
                FROM conversations
                WHERE owner_id = ? AND deleted_at IS NULL
                ORDER BY created_at DESC, id DESC
                LIMIT ?
                """,
                (owner_id, limit + 1),
            ).fetchall()
        else:
            rows = connection.execute(
                """
                SELECT id, owner_id, title, created_at
                FROM conversations
                WHERE owner_id = ? AND deleted_at IS NULL
                  AND (created_at < ? OR (created_at = ? AND id < ?))
                ORDER BY created_at DESC, id DESC
                LIMIT ?
                """,
                (
                    owner_id,
                    cursor_row["created_at"],
                    cursor_row["created_at"],
                    cursor_row["id"],
                    limit + 1,
                ),
            ).fetchall()
    return [dict(row) for row in rows]


def list_recent_conversations(repository, owner_id, limit=20, cursor=None):
    # The legacy creation cursor remains available through list_conversations.
    base = """WITH recent AS (
        SELECT c.id, c.owner_id, c.title, c.created_at,
               (SELECT MAX(m.created_at) FROM messages m WHERE m.conversation_id=c.id) AS last_message_at
        FROM conversations c WHERE c.owner_id=? AND c.deleted_at IS NULL
    )"""
    with repository.connection() as connection:
        position = None
        if cursor is not None:
            position = connection.execute(base + """
                SELECT COALESCE(last_message_at, created_at) AS activity FROM recent WHERE id=?
            """, (owner_id, cursor)).fetchone()
            if position is None:
                raise ValueError("invalid cursor")
        predicate = ""
        parameters = [owner_id]
        if position is not None:
            predicate = "WHERE (COALESCE(last_message_at, created_at), id) < (?, ?)"
            parameters.extend((position["activity"], cursor))
        rows = connection.execute(base + " SELECT * FROM recent " + predicate + """
            ORDER BY COALESCE(last_message_at, created_at) DESC, id DESC LIMIT ?
        """, (*parameters, limit + 1)).fetchall()
    return [dict(row) for row in rows]


def rename_conversation(repository, owner_id, conversation_id, title):
    with repository.transaction() as connection:
        changed = connection.execute(
            """
            UPDATE conversations
            SET title = ?
            WHERE owner_id = ? AND id = ? AND deleted_at IS NULL
            """,
            (title, owner_id, conversation_id),
        ).rowcount
        if changed != 1:
            return None
        row = connection.execute(
            """
            SELECT id, owner_id, title, created_at
            FROM conversations
            WHERE owner_id = ? AND id = ?
            """,
            (owner_id, conversation_id),
        ).fetchone()
    return dict(row) if row is not None else None


def get_conversation(repository, owner_id, conversation_id):
    with repository.connection() as connection:
        row = connection.execute(
            """
            SELECT id, owner_id, title, created_at
            FROM conversations
            WHERE owner_id = ? AND id = ? AND deleted_at IS NULL
            """,
            (owner_id, conversation_id),
        ).fetchone()
    return dict(row) if row is not None else None
