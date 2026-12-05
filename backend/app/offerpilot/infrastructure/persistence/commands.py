"""Command repository for idempotency handling."""

import hashlib
import json
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime

from app.offerpilot.domain.interview.errors import conflict_error, unavailable_error

_COMMAND_COLUMNS = """id, principal_id, session_id, action, idempotency_key, subject_id,
    request_hash, status, result_json, error_json, created_at_ms, updated_at_ms"""


@dataclass
class CommandSpec:
    """Command specification for creation."""

    id: str
    principal_id: str
    session_id: str
    action: str
    idempotency_key: str
    subject_id: str
    request_hash: str
    legacy_request_hashes: tuple[str, ...] = ()


@dataclass
class Command:
    """Command entity."""

    id: str
    principal_id: str
    session_id: str
    action: str
    idempotency_key: str
    subject_id: str
    request_hash: str
    status: str
    result: dict | None
    error: dict | None
    created_at: datetime
    updated_at: datetime


class CommandRepository:
    """Repository for command idempotency."""

    def __init__(self, db_path: str):
        self.db_path = db_path

    async def create_or_get(self, spec: CommandSpec) -> tuple[Command, bool]:
        """
        Create command or get existing one.

        Returns:
            Tuple of (Command, created: bool)
            created=True if new command was created
            created=False if existing command was returned
        """
        now_ms = int(datetime.now(UTC).timestamp() * 1000)

        conn = sqlite3.connect(self.db_path)
        try:
            # Serialize legacy lookup/migration with inserts from other instances.
            # Only the requested session/key is touched; command state is retained.
            conn.execute("BEGIN IMMEDIATE")
            rows = conn.execute(
                f"""SELECT {_COMMAND_COLUMNS} FROM interview_commands
                    WHERE principal_id IN ('', ?) AND session_id = ? AND action = ? AND idempotency_key = ?""",
                (spec.principal_id, spec.session_id, spec.action, spec.idempotency_key),
            ).fetchall()
            if len(rows) > 1:
                raise conflict_error("Interview command scope conflicts with a historical command")
            if rows:
                command = self._row_to_command(rows[0])
                same_hash = command.request_hash == spec.request_hash
                if command.principal_id == "":
                    same_hash = same_hash or command.request_hash in spec.legacy_request_hashes
                if not same_hash or command.subject_id != spec.subject_id:
                    raise conflict_error("clientAnswerId was already used with a different answer")
                if command.principal_id != spec.principal_id or command.request_hash != spec.request_hash:
                    try:
                        conn.execute(
                            "UPDATE interview_commands SET principal_id = ?, request_hash = ? WHERE id = ?",
                            (spec.principal_id, spec.request_hash, command.id),
                        )
                    except sqlite3.IntegrityError:
                        raise conflict_error("Interview command scope conflicts with a historical command") from None
                    command.principal_id = spec.principal_id
                    command.request_hash = spec.request_hash
                conn.commit()
                return command, False

            # Historical subject uniqueness must also survive the scope upgrade.
            if (
                spec.subject_id
                and conn.execute(
                    """SELECT 1 FROM interview_commands WHERE principal_id IN ('', ?) AND session_id = ? AND action = ? AND subject_id = ?""",
                    (spec.principal_id, spec.session_id, spec.action, spec.subject_id),
                ).fetchone()
            ):
                raise conflict_error("Question already has an accepted answer")
            # Try to insert
            cursor = conn.execute(
                """
                INSERT INTO interview_commands (
                    id, principal_id, session_id, action, idempotency_key, subject_id,
                    request_hash, status, created_at_ms, updated_at_ms
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT DO NOTHING
                """,
                (
                    spec.id,
                    spec.principal_id,
                    spec.session_id,
                    spec.action,
                    spec.idempotency_key,
                    spec.subject_id,
                    spec.request_hash,
                    "pending",
                    now_ms,
                    now_ms,
                ),
            )
            if cursor.rowcount == 1:
                command = self._row_to_command(conn.execute(f"SELECT {_COMMAND_COLUMNS} FROM interview_commands WHERE id = ?", (spec.id,)).fetchone())
                conn.commit()
                return command, True
            raise conflict_error("Interview command already exists")

        except sqlite3.Error:
            raise unavailable_error("Interview command storage is unavailable") from None
        finally:
            conn.close()

    async def get(self, command_id: str) -> Command:
        """Get command by ID."""
        conn = sqlite3.connect(self.db_path)
        try:
            cursor = conn.execute(
                """
                SELECT id, principal_id, session_id, action, idempotency_key, subject_id,
                       request_hash, status, result_json, error_json, created_at_ms, updated_at_ms
                FROM interview_commands
                WHERE id = ?
                """,
                (command_id,),
            )
            row = cursor.fetchone()
            if not row:
                raise ValueError("Interview command not found")

            return self._row_to_command(row)
        except sqlite3.Error:
            raise unavailable_error("Interview command storage is unavailable") from None
        finally:
            conn.close()

    async def transition(
        self,
        command_id: str,
        expected_status: str,
        new_status: str,
        result: dict | None = None,
        error: dict | None = None,
    ) -> Command:
        """
        Transition command status.

        Args:
            command_id: Command ID
            expected_status: Expected current status (for optimistic locking)
            new_status: New status to set
            result: Result data (for succeeded status)
            error: Error data (for failed status)

        Returns:
            Updated command

        Raises:
            ValueError if status transition fails
        """
        now_ms = int(datetime.now(UTC).timestamp() * 1000)

        result_json = json.dumps(result).encode("utf-8") if result else None
        error_json = json.dumps(error).encode("utf-8") if error else None

        conn = sqlite3.connect(self.db_path)
        try:
            cursor = conn.execute(
                """
                UPDATE interview_commands
                SET status = ?, result_json = ?, error_json = ?, updated_at_ms = ?
                WHERE id = ? AND status = ?
                """,
                (new_status, result_json, error_json, now_ms, command_id, expected_status),
            )
            conn.commit()

            if cursor.rowcount == 0:
                raise conflict_error("Interview command status changed")

            return await self.get(command_id)
        except sqlite3.Error:
            raise unavailable_error("Interview command storage is unavailable") from None
        finally:
            conn.close()

    def _row_to_command(self, row: tuple) -> Command:
        """Convert database row to Command."""
        (
            id_,
            principal_id,
            session_id,
            action,
            idempotency_key,
            subject_id,
            request_hash,
            status,
            result_json,
            error_json,
            created_at_ms,
            updated_at_ms,
        ) = row

        result = None
        if result_json:
            result = json.loads(result_json.decode("utf-8") if isinstance(result_json, bytes) else result_json)

        error = None
        if error_json:
            error = json.loads(error_json.decode("utf-8") if isinstance(error_json, bytes) else error_json)

        return Command(
            id=id_,
            principal_id=principal_id,
            session_id=session_id,
            action=action,
            idempotency_key=idempotency_key,
            subject_id=subject_id,
            request_hash=request_hash,
            status=status,
            result=result,
            error=error,
            created_at=datetime.utcfromtimestamp(created_at_ms / 1000),
            updated_at=datetime.utcfromtimestamp(updated_at_ms / 1000),
        )


def compute_request_hash(request_data: dict) -> str:
    """Compute SHA256 hash of request data."""
    # Sort keys for consistent hashing
    canonical = json.dumps(request_data, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
