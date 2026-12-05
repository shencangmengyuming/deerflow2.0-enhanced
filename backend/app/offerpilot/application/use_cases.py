"""Interview use cases."""

import asyncio
from datetime import UTC, datetime

from app.offerpilot.application.dto import (
    AnswerRequest,
    AnswerResponse,
    ReportRequest,
    ReportResponse,
    StartRequest,
    StartResponse,
    map_assessment_to_feedback,
    map_profile_to_dict,
    map_progress_to_dict,
    map_question_to_dict,
    map_report_to_dict,
    question_focus,
)
from app.offerpilot.domain.interview.entities import (
    AnswerPayload,
    AnswerRecord,
    InterviewConfig,
    InterviewSession,
)
from app.offerpilot.domain.interview.errors import DomainError, unavailable_error, validation_error
from app.offerpilot.domain.interview.ports import InterviewRepository, MaterialsInput
from app.offerpilot.domain.interview.service import InterviewService
from app.offerpilot.domain.interview.value_objects import (
    Difficulty,
    FeedbackMode,
    Focus,
    InputMode,
)
from app.offerpilot.domain.shared.types import SourceKind
from app.offerpilot.infrastructure.knowledge.retriever import InterviewKnowledgeRetriever
from app.offerpilot.infrastructure.persistence.commands import (
    CommandRepository,
    CommandSpec,
    compute_request_hash,
)
from app.offerpilot.interview.tracing import span


class InterviewUseCases:
    """Interview application use cases."""

    def __init__(
        self,
        service: InterviewService,
        repository: InterviewRepository,
        command_repository: CommandRepository | None = None,
        id_generator=None,
        default_model: str = "",
        knowledge_retriever: InterviewKnowledgeRetriever | None = None,
    ):
        self.service = service
        self.repository = repository
        self.command_repository = command_repository
        self.id_generator = id_generator
        self.default_model = default_model
        self.knowledge_retriever = knowledge_retriever

        # Per-session locks for concurrency control
        self._session_locks: dict[str, asyncio.Lock] = {}
        self._locks_mutex = asyncio.Lock()

    async def start(self, request: StartRequest) -> StartResponse:
        """Start new interview."""
        # Normalize config
        config_data = request.config
        focus = config_data.get("focus", "mixed")
        if focus == "project":
            focus = "projects"

        feedback_mode = config_data.get("feedbackMode", "immediate")
        if feedback_mode == "after_each":
            feedback_mode = "immediate"
        elif feedback_mode == "report_only":
            feedback_mode = "deferred"

        config = InterviewConfig(
            focus=Focus(focus),
            difficulty=Difficulty(config_data.get("difficulty", "medium")),
            question_count=config_data.get("questionCount", 5),
            language=config_data.get("language", "zh"),
            feedback_mode=FeedbackMode(feedback_mode),
        )

        # Parse materials
        materials_data = request.materials
        materials = MaterialsInput()

        if "jd" in materials_data:
            jd = materials_data["jd"]
            if isinstance(jd, str):
                materials.jd_text = jd
            elif isinstance(jd, dict):
                materials.jd_text = jd.get("text", "")
                materials.jd_name = jd.get("name", "")

        if "resume" in materials_data:
            resume = materials_data["resume"]
            if isinstance(resume, str):
                materials.resume_text = resume
            elif isinstance(resume, dict):
                materials.resume_text = resume.get("text", "")
                materials.resume_name = resume.get("name", "")

        # Start interview
        client_session_id = request.client_session_id or ""
        model = (request.model or "").strip() or self.default_model

        session, first_question = await self.service.start(
            client_session_id=client_session_id,
            model=model,
            config=config,
            materials=materials,
        )

        # Persist session
        with span("persist", count=0):
            await self.repository.create(session)

        # Build response
        return StartResponse(
            interview_id=session.id,
            state="questioning",
            profile=map_profile_to_dict(session.profile),
            question=map_question_to_dict(first_question, 1, session.profile),
            progress=map_progress_to_dict(session.progress()),
        )

    async def answer(self, request: AnswerRequest) -> AnswerResponse:
        """Process answer with idempotency and concurrency control."""
        for field, value in (("interviewId", request.interview_id), ("questionId", request.question_id), ("clientAnswerId", request.client_answer_id)):
            if not isinstance(value, str) or not value.strip():
                raise validation_error(field, f"{field} is required")
        # Get per-session lock
        lock = await self._get_session_lock(request.interview_id)

        async with lock:
            try:
                return await self._answer_with_idempotency(request)
            except DomainError:
                raise
            except Exception:
                raise unavailable_error("Interview answer failed") from None

    async def _get_session_lock(self, session_id: str) -> asyncio.Lock:
        """Get or create lock for session."""
        async with self._locks_mutex:
            if session_id not in self._session_locks:
                self._session_locks[session_id] = asyncio.Lock()
            return self._session_locks[session_id]

    async def _answer_with_idempotency(self, request: AnswerRequest) -> AnswerResponse:
        """Process answer with command idempotency."""
        if not self.command_repository or not self.id_generator:
            raise unavailable_error("Atomic interview answer persistence is not configured")
        answer = self._canonical_answer(request.answer)
        session = await self._recovery_session(request.interview_id)

        # Compute request hash
        request_dict = {
            "action": request.action,
            "interviewId": request.interview_id,
            "questionId": request.question_id,
            "answer": {"text": answer.text, "inputMode": answer.input_mode.value, "durationMs": answer.duration_ms},
        }
        request_hash = compute_request_hash(request_dict)

        # Create or get command
        command_spec = CommandSpec(
            id=self.id_generator.new_id("cmd"),
            principal_id=session.client_session_id,
            session_id=request.interview_id,
            action="answer",
            idempotency_key=request.client_answer_id,
            subject_id=request.question_id,
            request_hash=request_hash,
            legacy_request_hashes=self._legacy_answer_hashes(request_dict),
        )

        command, _ = await self.command_repository.create_or_get(command_spec)

        # If command already succeeded, return cached result
        if command.status == "succeeded" and command.result:
            return AnswerResponse(
                interview_id=command.result["interviewId"],
                state=command.result["state"],
                feedback=command.result["feedback"],
                next_question=command.result.get("nextQuestion"),
                progress=command.result["progress"],
                report_ready=command.result["reportReady"],
            )

        if command.status == "running":
            raise unavailable_error("Answer is already being processed; retry with the same clientAnswerId")
        if command.status not in {"pending", "failed"}:
            raise unavailable_error("Interview command has an invalid state")
        try:
            await self.command_repository.transition(command.id, command.status, "running")
        except DomainError:
            raise unavailable_error("Answer is already being processed; retry with the same clientAnswerId") from None

        try:
            await self.repository.append_answer_event(request.interview_id, command.id, "answer.started", request.question_id)
            return await self._answer_internal(request, command.id, answer)
        except BaseException as failure:
            try:
                await self.command_repository.transition(command.id, "running", "failed", error={"message": "Interview command failed", "type": "unavailable"})
                await self.repository.append_answer_event(request.interview_id, command.id, "answer.failed", request.question_id)
            except Exception:
                pass  # Failure bookkeeping must never replace the original failure.
            if isinstance(failure, (DomainError, asyncio.CancelledError)):
                raise
            if not isinstance(failure, Exception):
                raise
            raise unavailable_error("Interview answer failed") from None

    @staticmethod
    def _legacy_answer_hashes(canonical_request: dict) -> tuple[str, ...]:
        """Finite old raw-JSON aliases, omitting only typed default fields."""
        variants = [canonical_request["answer"]]
        for field, default in (("inputMode", "text"), ("durationMs", 0)):
            if canonical_request["answer"][field] == default:
                variants += [{key: value for key, value in variant.items() if key != field} for variant in variants]
        return tuple(compute_request_hash({**canonical_request, "answer": variant}) for variant in variants[1:])

    @staticmethod
    def _canonical_answer(data: dict) -> AnswerPayload:
        """Validate/default once; preserve Go text whitespace in hash and execution."""
        if not isinstance(data, dict):
            raise validation_error("answer", "Answer is required")
        text = data.get("text", "")
        if not isinstance(text, str) or not text.strip():
            raise validation_error("answer.text", "Answer text is required")
        mode = data.get("inputMode", "text")
        if mode not in ("text", "voice"):
            raise validation_error("answer.inputMode", "inputMode must be text or voice")
        duration = data.get("durationMs", 0)
        if type(duration) is not int or not 0 <= duration <= 9223372036854775807:
            raise validation_error("answer.durationMs", "durationMs must be a non-negative integer")
        return AnswerPayload(text, InputMode(mode), duration)

    async def _answer_internal(self, request: AnswerRequest, command_id: str, answer: AnswerPayload) -> AnswerResponse:
        """Process answer."""
        # Load session
        session = await self.repository.load(request.interview_id)
        expected_version = session.version

        # Process answer
        updated_session, next_question = await self.service.answer(
            session=session,
            question_id=request.question_id,
            answer=answer,
        )

        # Build response
        last_record = updated_session.answers[-1]
        focus = question_focus(last_record.question)
        deferred = updated_session.config.feedback_mode == FeedbackMode.DEFERRED

        feedback = map_assessment_to_feedback(
            question_id=request.question_id,
            assessment=last_record.assessment,
            focus=focus,
            deferred=deferred,
        )

        next_question_dict = None
        if next_question:
            next_question_dict = map_question_to_dict(next_question, len(updated_session.answers) + 1)

        response = AnswerResponse(
            interview_id=updated_session.id,
            state="questioning" if next_question else "completed",
            feedback=feedback,
            next_question=next_question_dict,
            progress={**map_progress_to_dict(updated_session.progress()), "current": len(updated_session.answers) + 1 if next_question else 0},
            report_ready=next_question is None,
        )
        with span("persist", count=len(updated_session.answers)):
            await self.repository.commit_answer(
                updated_session,
                expected_version,
                command_id,
                {
                    "interviewId": response.interview_id,
                    "state": response.state,
                    "feedback": response.feedback,
                    "nextQuestion": response.next_question,
                    "progress": response.progress,
                    "reportReady": response.report_ready,
                },
            )
        return response

    async def _recovery_session(self, interview_id: str) -> InterviewSession:
        if not interview_id.strip():
            raise validation_error("interviewId", "Interview ID is required")
        try:
            return await self.repository.load(interview_id)
        except DomainError:
            raise
        except Exception:
            raise unavailable_error("Interview recovery is unavailable") from None

    @staticmethod
    def _wire_state(session: InterviewSession) -> str:
        return "completed" if session.state.value == "completed" else "questioning"

    @staticmethod
    def _time(value: datetime) -> str:
        return value.replace(tzinfo=UTC).isoformat().replace("+00:00", "Z") if value.tzinfo is None else value.astimezone(UTC).isoformat().replace("+00:00", "Z")

    @staticmethod
    def _feedback(session: InterviewSession, record: AnswerRecord, *, review: bool = False) -> dict:
        point = next((point for point in session.profile.coverage if point.id == record.question.coverage_point_id), None)
        focus = "project" if (point and point.area == Focus.PROJECTS) or record.question.kind.value == "project" else "knowledge"
        deferred = not review and session.config.feedback_mode == FeedbackMode.DEFERRED and session.state.value != "completed"
        return map_assessment_to_feedback(record.question.id, record.assessment, focus, deferred)

    async def snapshot(self, interview_id: str) -> dict:
        session = await self._recovery_session(interview_id)
        progress = map_progress_to_dict(session.progress())
        progress["current"] = len(session.answers) + 1 if session.current_question else 0
        return {
            "interviewId": session.id,
            "state": self._wire_state(session),
            "profile": map_profile_to_dict(session.profile),
            "currentQuestion": map_question_to_dict(session.current_question, progress["current"], session.profile) if session.current_question else None,
            "turns": [{"question": map_question_to_dict(record.question, index + 1, session.profile), "answer": record.answer.text, "feedback": self._feedback(session, record)} for index, record in enumerate(session.answers)],
            "progress": progress,
            "reportReady": session.state.value == "completed",
        }

    async def review(self, interview_id: str) -> dict:
        session = await self._recovery_session(interview_id)
        turns = []
        for index, record in enumerate(session.answers):
            references, seen = [], set()
            for ref in record.question.evidence_refs:
                if ref.kind != SourceKind.KNOWLEDGE:
                    continue
                try:
                    evidence = self.knowledge_retriever.resolve_public_reference(ref)
                except Exception:
                    raise unavailable_error("Interview review reference could not be resolved") from None
                if ref.anchor_id in seen:
                    continue
                seen.add(ref.anchor_id)
                references.append({"evidenceId": ref.anchor_id, "title": evidence.title, "answer": evidence.private_body, "locator": ref.locator})
            turns.append(
                {
                    "question": map_question_to_dict(record.question, index + 1),
                    "answer": record.answer.text,
                    "inputMode": record.answer.input_mode.value,
                    "durationMs": record.answer.duration_ms,
                    "feedback": self._feedback(session, record, review=True),
                    "references": references,
                    "answeredAt": self._time(record.assessed_at),
                }
            )
        return {"schemaVersion": "1.0.0", "interviewId": session.id, "state": self._wire_state(session), "startedAt": self._time(session.started_at), "generatedAt": self._time(datetime.now(UTC)), "turns": turns}

    async def events(self, interview_id: str, after: int = 0, limit: int = 100) -> dict:
        if not isinstance(after, int) or isinstance(after, bool) or after < 0 or after > 9223372036854775807:
            raise validation_error("after", "after must be a non-negative integer")
        if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 1000:
            raise validation_error("limit", "limit must be between 1 and 1000")
        session = await self._recovery_session(interview_id)
        events = await self.repository.list_session_events(session.id, after, limit)
        return {"interviewId": session.id, "events": events, "nextSequence": events[-1]["sequence"] if events else after}

    async def report(self, request: ReportRequest) -> ReportResponse:
        """Publish one versioned report; competing instances return the CAS winner."""
        lock = await self._get_session_lock(request.interview_id)
        async with lock:
            session = await self.repository.load(request.interview_id)
            if session.report is None:
                expected = session.version
                report = await self.service.report(session)
                session.report = map_report_to_dict(session.id, report)
                session.version += 1
                try:
                    await self.repository.save(session, expected)
                except DomainError as error:
                    if error.http_status != 409:
                        raise
                    latest = await self.repository.load(session.id)
                    if latest.report is None:
                        raise
                    session = latest
            return ReportResponse(session.id, "completed", session.report)
