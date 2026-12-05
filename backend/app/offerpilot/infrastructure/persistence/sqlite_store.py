"""SQLite repository for interview sessions."""

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from app.offerpilot.domain.interview.entities import (
    AnswerPayload,
    AnswerRecord,
    Assessment,
    ClaimCheck,
    CoveragePoint,
    InterviewConfig,
    InterviewSession,
    InterviewState,
    JDProfile,
    PolicyDecision,
    Profile,
    ProfilePoint,
    Question,
    QuestionAdaptation,
    ResumeProfile,
)
from app.offerpilot.domain.interview.errors import conflict_error, not_found_error, unavailable_error
from app.offerpilot.domain.interview.value_objects import (
    ClaimVerdict,
    Difficulty,
    FeedbackMode,
    Focus,
    InputMode,
    PolicyAction,
    QuestionKind,
)
from app.offerpilot.domain.shared.types import (
    EvidenceRef,
    SourceAnchor,
    SourceCollection,
    SourceDocument,
    SourceKind,
)


class SQLiteInterviewStore:
    """SQLite-based interview repository."""

    def __init__(self, db_path: str):
        self.db_path = db_path
        self._init_db()

    @staticmethod
    def _milliseconds(value: datetime) -> int:
        """Domain naive datetimes denote UTC, independent of the process timezone."""
        return int((value.replace(tzinfo=UTC) if value.tzinfo is None else value).timestamp() * 1000)

    def _init_db(self):
        """Initialize database with schema."""
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)

        conn = sqlite3.connect(self.db_path)
        conn.execute("PRAGMA busy_timeout = 5000")
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
        conn.execute("PRAGMA foreign_keys = ON")

        # Run migrations
        self._run_migrations(conn)
        conn.close()

    def _run_migrations(self, conn: sqlite3.Connection):
        """Run schema migrations."""
        # Create migration tracking table
        conn.execute("""
            CREATE TABLE IF NOT EXISTS interview_store_migrations (
                version INTEGER PRIMARY KEY,
                applied_at_ms INTEGER NOT NULL
            )
        """)

        migrations = [
            self._migration_v1,
            self._migration_v2,
            self._migration_v3,
        ]

        for version, migration in enumerate(migrations, start=1):
            cursor = conn.execute(
                "SELECT 1 FROM interview_store_migrations WHERE version = ?",
                (version,),
            )
            if cursor.fetchone():
                continue

            migration(conn)
            now_ms = self._milliseconds(datetime.now(UTC))
            conn.execute(
                "INSERT INTO interview_store_migrations (version, applied_at_ms) VALUES (?, ?)",
                (version, now_ms),
            )
            conn.commit()

    def _migration_v1(self, conn: sqlite3.Connection):
        """Create interview_sessions table."""
        conn.execute("""
            CREATE TABLE IF NOT EXISTS interview_sessions (
                id TEXT PRIMARY KEY,
                version INTEGER NOT NULL CHECK (version >= 0),
                snapshot_json BLOB NOT NULL,
                created_at_ms INTEGER NOT NULL,
                updated_at_ms INTEGER NOT NULL
            )
        """)

    def _migration_v2(self, conn: sqlite3.Connection):
        """Create command and event tables."""
        conn.execute("""
            CREATE TABLE IF NOT EXISTS interview_commands (
                id TEXT PRIMARY KEY,
                principal_id TEXT NOT NULL DEFAULT '',
                session_id TEXT NOT NULL,
                action TEXT NOT NULL,
                idempotency_key TEXT NOT NULL,
                subject_id TEXT NOT NULL DEFAULT '',
                request_hash TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN ('pending', 'running', 'succeeded', 'failed')),
                result_json BLOB,
                error_json BLOB,
                created_at_ms INTEGER NOT NULL,
                updated_at_ms INTEGER NOT NULL,
                UNIQUE (principal_id, session_id, action, idempotency_key)
            )
        """)

        conn.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS interview_commands_subject_unique
                ON interview_commands (principal_id, session_id, action, subject_id)
                WHERE subject_id <> ''
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS interview_session_events (
                session_id TEXT NOT NULL,
                sequence INTEGER NOT NULL CHECK (sequence > 0),
                event_id TEXT NOT NULL UNIQUE,
                command_id TEXT NOT NULL DEFAULT '',
                event_type TEXT NOT NULL,
                payload_json BLOB NOT NULL,
                created_at_ms INTEGER NOT NULL,
                PRIMARY KEY (session_id, sequence)
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS interview_session_cursors (
                session_id TEXT PRIMARY KEY,
                last_sequence INTEGER NOT NULL CHECK (last_sequence >= 0)
            )
        """)

    def _migration_v3(self, conn: sqlite3.Connection):
        """Create recovery tables."""
        conn.execute("""
            CREATE TABLE IF NOT EXISTS interview_checkpoints (
                id TEXT PRIMARY KEY,
                run_id TEXT NOT NULL,
                command_id TEXT NOT NULL DEFAULT '',
                session_id TEXT NOT NULL,
                sequence INTEGER NOT NULL CHECK (sequence >= 0),
                state_json BLOB NOT NULL,
                created_at_ms INTEGER NOT NULL,
                UNIQUE (run_id, sequence)
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS interview_model_invocations (
                id TEXT PRIMARY KEY,
                run_id TEXT NOT NULL,
                command_id TEXT NOT NULL DEFAULT '',
                session_id TEXT NOT NULL,
                agent TEXT NOT NULL,
                request_hash TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN ('pending', 'running', 'succeeded', 'failed', 'manual_review')),
                attempt INTEGER NOT NULL CHECK (attempt > 0),
                result_json BLOB,
                error_json BLOB,
                created_at_ms INTEGER NOT NULL,
                updated_at_ms INTEGER NOT NULL,
                UNIQUE (run_id, request_hash, attempt)
            )
        """)

    async def create(self, session: InterviewSession) -> None:
        """Create new interview session."""
        snapshot_json = self._serialize_session(session)
        now_ms = self._milliseconds(datetime.now(UTC))

        conn = sqlite3.connect(self.db_path)
        try:
            cursor = conn.execute(
                """
                INSERT INTO interview_sessions (id, version, snapshot_json, created_at_ms, updated_at_ms)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(id) DO NOTHING
                """,
                (session.id, session.version, snapshot_json, now_ms, now_ms),
            )
            conn.commit()
            if cursor.rowcount == 0:
                raise conflict_error(f"Interview {session.id} already exists")
        finally:
            conn.close()

    async def load(self, interview_id: str) -> InterviewSession:
        """Load interview session by ID."""
        conn = sqlite3.connect(self.db_path)
        try:
            cursor = conn.execute(
                "SELECT version, snapshot_json FROM interview_sessions WHERE id = ?",
                (interview_id,),
            )
            row = cursor.fetchone()
            if not row:
                raise not_found_error(f"Interview {interview_id} not found")

            version, snapshot_json = row
            session = self._deserialize_session(snapshot_json)

            # Verify consistency
            if session.id != interview_id or session.version != version:
                raise ValueError(f"Corrupt snapshot for interview {interview_id}")

            return session
        finally:
            conn.close()

    async def save(self, session: InterviewSession, expected_version: int) -> None:
        """Save session with optimistic locking."""
        if session.version != expected_version + 1:
            raise conflict_error(f"Version mismatch for interview {session.id}")

        snapshot_json = self._serialize_session(session)
        now_ms = self._milliseconds(datetime.now(UTC))

        conn = sqlite3.connect(self.db_path)
        try:
            cursor = conn.execute(
                """
                UPDATE interview_sessions
                SET version = ?, snapshot_json = ?, updated_at_ms = ?
                WHERE id = ? AND version = ?
                """,
                (session.version, snapshot_json, now_ms, session.id, expected_version),
            )
            conn.commit()

            if cursor.rowcount == 0:
                # Check if not found or version conflict
                check = conn.execute("SELECT 1 FROM interview_sessions WHERE id = ?", (session.id,))
                if not check.fetchone():
                    raise not_found_error(f"Interview {session.id} not found")
                raise conflict_error(f"Interview {session.id} version conflict")
        except sqlite3.Error:
            conn.rollback()
            raise unavailable_error("Interview persistence is temporarily unavailable") from None
        finally:
            conn.close()

    async def commit_answer(self, session: InterviewSession, expected_version: int, command_id: str, result: dict) -> None:
        """Publish the snapshot, committed event and replay result atomically."""
        if session.version != expected_version + 1:
            raise conflict_error("Interview version conflict")
        snapshot = self._serialize_session(session)
        result_json = json.dumps(result, ensure_ascii=False).encode("utf-8")
        now_ms = int(datetime.now(UTC).timestamp() * 1000)
        conn = sqlite3.connect(self.db_path)
        try:
            with conn:
                updated = conn.execute(
                    "UPDATE interview_sessions SET version = ?, snapshot_json = ?, updated_at_ms = ? WHERE id = ? AND version = ?",
                    (session.version, snapshot, now_ms, session.id, expected_version),
                )
                if updated.rowcount != 1:
                    if not conn.execute("SELECT 1 FROM interview_sessions WHERE id = ?", (session.id,)).fetchone():
                        raise not_found_error("Interview not found")
                    raise conflict_error("Interview version conflict")
                updated = conn.execute(
                    """UPDATE interview_commands SET status = 'succeeded', result_json = ?, error_json = NULL, updated_at_ms = ?
                       WHERE id = ? AND session_id = ? AND action = 'answer' AND status = 'running' AND subject_id = ?""",
                    (result_json, now_ms, command_id, session.id, session.answers[-1].question.id),
                )
                if updated.rowcount != 1:
                    raise conflict_error("Interview command status changed")
                self._append_event(
                    conn,
                    session.id,
                    command_id,
                    "answer.committed",
                    {
                        "questionId": session.answers[-1].question.id,
                        "status": "succeeded",
                        "state": session.state.value,
                        "nextQuestionId": session.current_question.id if session.current_question else "",
                        "answeredCount": len(session.answers),
                    },
                    now_ms,
                )
        except sqlite3.Error:
            raise unavailable_error("Interview answer could not be committed") from None
        finally:
            conn.close()

    @staticmethod
    def _append_event(conn, session_id: str, command_id: str, event_type: str, payload: dict, now_ms: int) -> None:
        sequence = conn.execute(
            """INSERT INTO interview_session_cursors (session_id, last_sequence) VALUES (?, 1)
               ON CONFLICT(session_id) DO UPDATE SET last_sequence = last_sequence + 1 RETURNING last_sequence""",
            (session_id,),
        ).fetchone()[0]
        conn.execute(
            """INSERT INTO interview_session_events (session_id, sequence, event_id, command_id, event_type, payload_json, created_at_ms)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (session_id, sequence, "event-" + uuid4().hex, command_id, event_type, json.dumps(payload).encode("utf-8"), now_ms),
        )

    async def append_answer_event(self, session_id: str, command_id: str, event_type: str, question_id: str) -> None:
        """Persist lifecycle metadata only; never persist answer/provider text here."""
        if event_type not in {"answer.started", "answer.failed"}:
            raise ValueError("Invalid answer event")
        conn = sqlite3.connect(self.db_path)
        try:
            with conn:
                self._append_event(
                    conn,
                    session_id,
                    command_id,
                    event_type,
                    {
                        "questionId": question_id,
                        "status": "running" if event_type == "answer.started" else "failed",
                    },
                    int(datetime.now(UTC).timestamp() * 1000),
                )
        except sqlite3.Error:
            raise unavailable_error("Interview event storage is unavailable") from None
        finally:
            conn.close()

    async def list_session_events(self, session_id: str, after: int, limit: int) -> list[dict]:
        conn = sqlite3.connect(self.db_path)
        try:
            rows = conn.execute(
                """SELECT event_id, sequence, command_id, event_type, created_at_ms FROM interview_session_events
                   WHERE session_id = ? AND sequence > ? ORDER BY sequence LIMIT ?""",
                (session_id, after, limit),
            ).fetchall()
            return [
                dict(eventId=event_id, sequence=sequence, commandId=command_id, type=event_type, createdAt=datetime.fromtimestamp(created_ms / 1000, UTC).isoformat().replace("+00:00", "Z"))
                for event_id, sequence, command_id, event_type, created_ms in rows
            ]
        except sqlite3.Error:
            raise unavailable_error("Interview events are unavailable") from None
        finally:
            conn.close()

    def _serialize_session(self, session: InterviewSession) -> bytes:
        """Serialize session to JSON blob."""
        # Extract source contents
        source_contents = {}
        if session.sources:
            source_contents = {doc_id: doc.content for doc_id, doc in session.sources.documents.items()}

        # Build snapshot matching Go structure
        snapshot = {
            "session": self._session_to_dict(session),
            "sourceContents": source_contents if source_contents else None,
        }

        return json.dumps(snapshot, separators=(",", ":"), ensure_ascii=False).encode("utf-8")

    def _deserialize_session(self, snapshot_json: bytes) -> InterviewSession:
        """Deserialize session from JSON blob."""
        snapshot = json.loads(snapshot_json.decode("utf-8"))
        session_data = snapshot["session"]
        source_contents = snapshot.get("sourceContents", {}) or {}

        session = self._dict_to_session(session_data)

        # Restore source contents
        if session.sources and source_contents:
            for doc_id, content in source_contents.items():
                if doc_id in session.sources.documents:
                    session.sources.documents[doc_id].content = content

        return session

    def _session_to_dict(self, session: InterviewSession) -> dict:
        """Convert session to dict (camelCase for Go compatibility)."""
        return {
            "id": session.id,
            "clientSessionId": session.client_session_id,
            "model": session.model,
            "config": {
                "focus": session.config.focus.value,
                "difficulty": session.config.difficulty.value,
                "questionCount": session.config.question_count,
                "language": session.config.language,
                "feedbackMode": session.config.feedback_mode.value,
            },
            "state": session.state.value,
            "profile": self._profile_to_dict(session.profile),
            "sources": self._sources_to_dict(session.sources) if session.sources else None,
            "answers": [self._answer_record_to_dict(rec) for rec in session.answers],
            "currentQuestion": (self._question_to_dict(session.current_question) if session.current_question else None),
            "coverageCursor": session.coverage_cursor,
            "startedAt": self._milliseconds(session.started_at),
            "completedAt": (self._milliseconds(session.completed_at) if session.completed_at else None),
            "version": session.version,
            "report": session.report,
        }

    def _dict_to_session(self, data: dict) -> InterviewSession:
        """Convert dict to session."""
        session = InterviewSession(
            id=data["id"],
            client_session_id=data["clientSessionId"],
            model=data["model"],
            config=InterviewConfig(
                focus=Focus(data["config"]["focus"]),
                difficulty=Difficulty(data["config"]["difficulty"]),
                question_count=data["config"]["questionCount"],
                language=data["config"]["language"],
                feedback_mode=FeedbackMode(data["config"]["feedbackMode"]),
            ),
            state=InterviewState(data["state"]),
            profile=self._dict_to_profile(data["profile"]),
            sources=(self._dict_to_sources(data["sources"]) if data.get("sources") else None),
            answers=[self._dict_to_answer_record(rec) for rec in data["answers"]],
            current_question=(self._dict_to_question(data["currentQuestion"]) if data.get("currentQuestion") else None),
            coverage_cursor=data["coverageCursor"],
            started_at=datetime.utcfromtimestamp(data["startedAt"] / 1000),
            completed_at=(datetime.utcfromtimestamp(data["completedAt"] / 1000) if data.get("completedAt") else None),
            version=data["version"],
            report=data.get("report"),
        )
        session.profile.sources = session.sources
        # Old snapshots had neither area nor root IDs. Recover from existing
        # evidence and the explicit adaptation parent chain, never model text.
        questions = [record.question for record in session.answers]
        if session.current_question:
            questions.append(session.current_question)
        roots = {}
        for question in questions:
            if not question.root_id:
                parent = question.adaptation.based_on_question_id
                question.root_id = roots.get(parent, parent or question.id) if question.adaptation.depth else question.id
            roots[question.id] = question.root_id
        return session

    def _profile_to_dict(self, profile: Profile) -> dict:
        """Convert profile to dict."""
        return {
            "jd": {
                "title": profile.jd.title,
                "requirements": [self._profile_point_to_dict(p) for p in profile.jd.requirements],
                "responsibilities": [self._profile_point_to_dict(p) for p in profile.jd.responsibilities],
            },
            "resume": {
                "skills": profile.resume.skills,
                "projects": [self._profile_point_to_dict(p) for p in profile.resume.projects],
            },
            "coverage": [self._coverage_point_to_dict(p) for p in profile.coverage],
        }

    def _dict_to_profile(self, data: dict) -> Profile:
        """Convert dict to profile."""
        return Profile(
            jd=JDProfile(
                title=data["jd"]["title"],
                requirements=[self._dict_to_profile_point(p) for p in data["jd"]["requirements"]],
                responsibilities=[self._dict_to_profile_point(p) for p in data["jd"]["responsibilities"]],
            ),
            resume=ResumeProfile(
                skills=data["resume"]["skills"],
                projects=[self._dict_to_profile_point(p) for p in data["resume"]["projects"]],
            ),
            coverage=[self._dict_to_coverage_point(p) for p in data["coverage"]],
        )

    def _profile_point_to_dict(self, point: ProfilePoint) -> dict:
        return {
            "id": point.id,
            "label": point.label,
            "evidenceRefs": [self._evidence_ref_to_dict(ref) for ref in point.evidence_refs],
        }

    def _dict_to_profile_point(self, data: dict) -> ProfilePoint:
        return ProfilePoint(
            id=data["id"],
            label=data["label"],
            evidence_refs=[self._dict_to_evidence_ref(ref) for ref in data["evidenceRefs"]],
        )

    def _coverage_point_to_dict(self, point: CoveragePoint) -> dict:
        return {
            "id": point.id,
            "label": point.label,
            "priority": point.priority,
            "area": point.area.value if point.area is not None else None,
            "evidenceRefs": [self._evidence_ref_to_dict(ref) for ref in point.evidence_refs],
        }

    def _dict_to_coverage_point(self, data: dict) -> CoveragePoint:
        return CoveragePoint(
            id=data["id"],
            label=data["label"],
            priority=data["priority"],
            area=Focus(data["area"]) if data.get("area") else (Focus.PROJECTS if any(ref["kind"] == "resume" for ref in data["evidenceRefs"]) else Focus.KNOWLEDGE),
            evidence_refs=[self._dict_to_evidence_ref(ref) for ref in data["evidenceRefs"]],
        )

    def _sources_to_dict(self, sources: SourceCollection) -> dict:
        return {
            "documents": {id: self._document_to_dict(doc) for id, doc in sources.documents.items()},
            "anchors": {id: self._anchor_to_dict(anchor) for id, anchor in sources.anchors.items()},
        }

    def _dict_to_sources(self, data: dict) -> SourceCollection:
        return SourceCollection(
            documents={id: self._dict_to_document(doc) for id, doc in data["documents"].items()},
            anchors={id: self._dict_to_anchor(anchor) for id, anchor in data["anchors"].items()},
        )

    def _document_to_dict(self, doc: SourceDocument) -> dict:
        return {"id": doc.id, "kind": doc.kind.value, "name": doc.name, "content": ""}

    def _dict_to_document(self, data: dict) -> SourceDocument:
        return SourceDocument(
            id=data["id"],
            kind=SourceKind(data["kind"]),
            name=data["name"],
            content=data.get("content", ""),
        )

    def _anchor_to_dict(self, anchor: SourceAnchor) -> dict:
        return {
            "id": anchor.id,
            "sourceId": anchor.source_id,
            "kind": anchor.kind.value,
            "locator": anchor.locator,
            "text": anchor.text,
        }

    def _dict_to_anchor(self, data: dict) -> SourceAnchor:
        return SourceAnchor(
            id=data["id"],
            source_id=data["sourceId"],
            kind=SourceKind(data["kind"]),
            locator=data["locator"],
            text=data["text"],
        )

    def _question_to_dict(self, question: Question) -> dict:
        return {
            "id": question.id,
            "text": question.text,
            "kind": question.kind.value,
            "difficulty": question.difficulty.value,
            "coveragePointId": question.coverage_point_id,
            "rootId": question.root_id,
            "evidenceRefs": [self._evidence_ref_to_dict(ref) for ref in question.evidence_refs],
            "adaptation": {
                "trigger": question.adaptation.trigger.value,
                "reason": question.adaptation.reason,
                "difficulty": question.adaptation.difficulty.value,
                "basedOnQuestionId": question.adaptation.based_on_question_id,
                "followUpAxis": question.adaptation.follow_up_axis,
                "depth": question.adaptation.depth,
            },
        }

    def _dict_to_question(self, data: dict) -> Question:
        return Question(
            id=data["id"],
            text=data["text"],
            kind=QuestionKind(data["kind"]),
            difficulty=Difficulty(data["difficulty"]),
            coverage_point_id=data["coveragePointId"],
            root_id=data.get("rootId", ""),
            evidence_refs=[self._dict_to_evidence_ref(ref) for ref in data["evidenceRefs"]],
            adaptation=QuestionAdaptation(
                trigger=PolicyAction(data["adaptation"]["trigger"]),
                reason=data["adaptation"]["reason"],
                difficulty=Difficulty(data["adaptation"]["difficulty"]),
                based_on_question_id=data["adaptation"]["basedOnQuestionId"],
                follow_up_axis=data["adaptation"]["followUpAxis"],
                depth=data["adaptation"]["depth"],
            ),
        )

    def _answer_record_to_dict(self, record: AnswerRecord) -> dict:
        return {
            "question": self._question_to_dict(record.question),
            "answer": {
                "text": record.answer.text,
                "inputMode": record.answer.input_mode.value,
                "durationMs": record.answer.duration_ms,
            },
            "assessment": self._assessment_to_dict(record.assessment),
            "assessedAt": self._milliseconds(record.assessed_at),
            "decision": self._decision_to_dict(record.decision) if record.decision else None,
        }

    def _dict_to_answer_record(self, data: dict) -> AnswerRecord:
        return AnswerRecord(
            question=self._dict_to_question(data["question"]),
            answer=AnswerPayload(
                text=data["answer"]["text"],
                input_mode=InputMode(data["answer"]["inputMode"]),
                duration_ms=data["answer"]["durationMs"],
            ),
            assessment=self._dict_to_assessment(data["assessment"]),
            assessed_at=datetime.utcfromtimestamp(data["assessedAt"] / 1000),
            decision=self._dict_to_decision(data["decision"]) if data.get("decision") else None,
        )

    def _decision_to_dict(self, decision: PolicyDecision) -> dict:
        return {
            "action": decision.action.value,
            "reason": decision.reason,
            "difficulty": decision.difficulty.value,
            "coveragePointId": decision.coverage_point_id,
            "rootId": decision.root_id,
            "followUpAxis": decision.follow_up_axis,
            "followUpDepth": decision.follow_up_depth,
        }

    def _dict_to_decision(self, data: dict) -> PolicyDecision:
        return PolicyDecision(PolicyAction(data["action"]), data["reason"], Difficulty(data["difficulty"]), data["coveragePointId"], data.get("rootId", ""), data.get("followUpAxis", ""), data.get("followUpDepth", 0))

    def _assessment_to_dict(self, assessment: Assessment) -> dict:
        return {
            "correctness": assessment.correctness,
            "depth": assessment.depth,
            "specificity": assessment.specificity,
            "ownership": assessment.ownership,
            "metrics": assessment.metrics,
            "tradeoffs": assessment.tradeoffs,
            "strengths": assessment.strengths,
            "gaps": assessment.gaps,
            "factualErrors": assessment.factual_errors,
            "claimChecks": [self._claim_check_to_dict(c) for c in assessment.claim_checks],
            "evidenceRefs": [self._evidence_ref_to_dict(ref) for ref in assessment.evidence_refs],
        }

    def _dict_to_assessment(self, data: dict) -> Assessment:
        return Assessment(
            correctness=data["correctness"],
            depth=data["depth"],
            specificity=data["specificity"],
            ownership=data["ownership"],
            metrics=data["metrics"],
            tradeoffs=data["tradeoffs"],
            strengths=data.get("strengths", []),
            gaps=data.get("gaps", []),
            factual_errors=data.get("factualErrors", []),
            claim_checks=[self._dict_to_claim_check(c) for c in data.get("claimChecks", [])],
            evidence_refs=[self._dict_to_evidence_ref(ref) for ref in data.get("evidenceRefs", [])],
        )

    def _claim_check_to_dict(self, check: ClaimCheck) -> dict:
        return {
            "claim": check.claim,
            "verdict": check.verdict.value,
            "evidenceRefs": [self._evidence_ref_to_dict(ref) for ref in check.evidence_refs],
        }

    def _dict_to_claim_check(self, data: dict) -> ClaimCheck:
        return ClaimCheck(
            claim=data["claim"],
            verdict=ClaimVerdict(data["verdict"]),
            evidence_refs=[self._dict_to_evidence_ref(ref) for ref in data["evidenceRefs"]],
        )

    def _evidence_ref_to_dict(self, ref: EvidenceRef) -> dict:
        return {
            "sourceId": ref.source_id,
            "kind": ref.kind.value,
            "anchorId": ref.anchor_id,
            "locator": ref.locator,
            "quote": ref.quote,
        }

    def _dict_to_evidence_ref(self, data: dict) -> EvidenceRef:
        return EvidenceRef(
            source_id=data["sourceId"],
            kind=SourceKind(data["kind"]),
            anchor_id=data["anchorId"],
            locator=data["locator"],
            quote=data["quote"],
        )
