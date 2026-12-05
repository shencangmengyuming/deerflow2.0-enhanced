"""Interview domain service."""

from dataclasses import replace
from datetime import datetime

from app.offerpilot.domain.interview.entities import (
    AnswerPayload,
    AnswerRecord,
    InterviewConfig,
    InterviewSession,
    InterviewState,
    PolicyDecision,
    Question,
    Report,
)
from app.offerpilot.domain.interview.errors import (
    invalid_state_error,
    unavailable_error,
    validation_error,
)
from app.offerpilot.domain.interview.policy import (
    derive_policy,
    normalize_assessment,
)
from app.offerpilot.domain.interview.ports import (
    AnswerAssessor,
    AssessmentContext,
    MaterialsInput,
    ProfileBuilder,
    QuestionContext,
    QuestionGenerator,
    ReportGenerator,
)
from app.offerpilot.domain.interview.value_objects import PolicyAction
from app.offerpilot.interview.tracing import span


class InterviewService:
    """
    Interview domain service.
    Orchestrates interview lifecycle: start → answer → report.
    """

    def __init__(
        self,
        profile_builder: ProfileBuilder,
        question_generator: QuestionGenerator,
        answer_assessor: AnswerAssessor,
        report_generator: ReportGenerator,
        id_generator,
        coverage_planner=None,
    ):
        self.profile_builder = profile_builder
        self.question_generator = question_generator
        self.answer_assessor = answer_assessor
        self.report_generator = report_generator
        self.id_generator = id_generator
        self.coverage_planner = coverage_planner

    async def start(
        self,
        client_session_id: str,
        model: str,
        config: InterviewConfig,
        materials: MaterialsInput,
    ) -> tuple[InterviewSession, Question]:
        """
        Start new interview.
        Returns initialized session and first question.
        """
        # Extract profile from materials
        profile = await self.profile_builder.build(replace(materials, model=model or None), config.focus.value)

        if len(profile.coverage) == 0:
            raise validation_error(
                "materials",
                "JD, resume, or retrieved knowledge must contain at least one usable anchor",
            )

        # Create session
        interview_id = self.id_generator.new_id("interview")
        session = InterviewSession(
            id=interview_id,
            client_session_id=client_session_id,
            model=model,
            config=config,
            state=InterviewState.AWAITING_ANSWER,
            profile=profile,
            sources=profile.sources,
            answers=[],
            current_question=None,
            coverage_cursor=0,
            started_at=datetime.utcnow(),
            completed_at=None,
            version=1,
        )

        # Generate first question
        first_question = await self._generate_question(
            session=session,
            decision=PolicyDecision(PolicyAction.INITIAL, "start with the highest-priority uncovered material anchor", config.difficulty, profile.coverage[0].id),
        )

        session.current_question = first_question
        return session, first_question

    async def answer(
        self,
        session: InterviewSession,
        question_id: str,
        answer: AnswerPayload,
    ) -> tuple[InterviewSession, Question | None]:
        """
        Process answer, generate next question.
        Returns updated session and next question (or None if completed).
        """
        # Validate state
        if session.state != InterviewState.AWAITING_ANSWER:
            raise invalid_state_error(f"Interview {session.id} is in state {session.state}, cannot answer")

        if session.current_question is None:
            raise invalid_state_error(f"Interview {session.id} has no current question")

        if session.current_question.id != question_id:
            raise validation_error(
                "questionId",
                f"Expected question {session.current_question.id}, got {question_id}",
            )

        # Assess answer
        assessment = normalize_assessment(await self.answer_assessor.assess(AssessmentContext(session.model, session.profile, session.current_question, answer.text, session.answers)))

        # Decide next policy
        with span("policy", count=len(session.answers) + 1):
            decision = derive_policy(session, assessment)

        # Generate next question or complete
        next_question = None
        if decision.action != PolicyAction.COMPLETE:
            pending_record = AnswerRecord(session.current_question, answer, assessment, datetime.utcnow(), decision)
            if decision.action == PolicyAction.ADVANCE:
                if self.coverage_planner is None:
                    raise unavailable_error("Interview coverage planner is unavailable")
                selection = await self.coverage_planner.plan(replace(session, answers=[*session.answers, pending_record]))
                decision = replace(decision, coverage_point_id=selection.coverage_point_id, reason=selection.reason)
                pending_record.decision = decision
            next_question = await self._generate_question(
                session=session,
                decision=decision,
                answer_history=[*session.answers, pending_record],
            )

        # Apply answer to session
        session.apply_answer(answer, assessment, next_question)
        session.answers[-1].decision = decision

        return session, next_question

    async def report(self, session: InterviewSession) -> Report:
        """Generate final interview report."""
        if session.state != InterviewState.COMPLETED:
            raise invalid_state_error(f"Interview {session.id} is not completed, cannot generate report")

        return await self.report_generator.generate(session)

    async def _generate_question(
        self,
        session: InterviewSession,
        decision: PolicyDecision,
        answer_history: list[AnswerRecord] | None = None,
    ) -> Question:
        """Generate question based on policy decision."""
        # Select coverage point
        next_cursor = session.coverage_cursor
        if decision.action in {PolicyAction.INITIAL, PolicyAction.ADVANCE}:
            coverage_point_id = decision.coverage_point_id
            position = next((i for i, point in enumerate(session.profile.coverage) if point.id == coverage_point_id), None)
            if position is None:
                raise unavailable_error("Interview coverage target is invalid")
            next_cursor = position + 1
        else:
            # Follow-up or prerequisite on same coverage point
            coverage_point_id = session.current_question.coverage_point_id if session.current_question else session.profile.coverage[0].id

        # Build context
        history = [rec.question for rec in session.answers]
        if session.current_question is not None:
            history.append(session.current_question)
        decision = replace(decision, coverage_point_id=coverage_point_id)
        context = QuestionContext(
            model=session.model,
            profile=session.profile,
            previous_questions=history,
            policy_decision=decision.reason,
            coverage_point_id=coverage_point_id,
            difficulty=decision.difficulty.value,
            decision=decision,
            language=session.config.language,
            history=list(answer_history if answer_history is not None else session.answers),
        )

        # Generate question
        generated = await self.question_generator.generate(context)
        session.coverage_cursor = next_cursor
        return generated
