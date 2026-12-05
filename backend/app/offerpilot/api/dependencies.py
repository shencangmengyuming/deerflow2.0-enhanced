"""Application dependency ownership and health state during the migration."""

from dataclasses import dataclass
from typing import TYPE_CHECKING

from fastapi import Request

from app.offerpilot.application.use_cases import InterviewUseCases
from app.offerpilot.config.settings import OfferPilotSettings
from app.offerpilot.domain.interview.ports import AnswerAssessor, ProfileBuilder, QuestionGenerator, ReportGenerator
from app.offerpilot.domain.interview.service import InterviewService
from app.offerpilot.domain.session.memory import ChatMemory
from app.offerpilot.domain.session.store import SessionStore
from app.offerpilot.infrastructure.knowledge import InterviewKnowledgeRetriever, KnowledgeIndex
from app.offerpilot.infrastructure.persistence.commands import CommandRepository
from app.offerpilot.infrastructure.persistence.sqlite_store import SQLiteInterviewStore
from app.offerpilot.infrastructure.speech.speech_service import SpeechServiceInterface
from app.offerpilot.model_gateway import OfferPilotModelGateway

if TYPE_CHECKING:
    from app.offerpilot.chat import ChatService
    from app.offerpilot.crawler import WebCrawler
    from app.offerpilot.job_match import ResumeMatcher
    from app.offerpilot.resume_diagnosis import ResumeDiagnostician


@dataclass(frozen=True)
class OfferPilotServices:
    """Immutable composition snapshot; absent capabilities stay unavailable.

    Pending service types remain opaque until their tasks add real interfaces.
    Core infrastructure may be absent before or after the application lifespan.
    """

    settings: OfferPilotSettings | None = None
    database: SQLiteInterviewStore | None = None
    command_repository: CommandRepository | None = None
    session_store: SessionStore | None = None
    chat_memory: ChatMemory | None = None
    knowledge_index: KnowledgeIndex | None = None
    knowledge_retriever: InterviewKnowledgeRetriever | None = None
    model_gateway: OfferPilotModelGateway | None = None
    chat_service: "ChatService | None" = None
    profile_builder: ProfileBuilder | None = None
    question_generator: QuestionGenerator | None = None
    answer_assessor: AnswerAssessor | None = None
    report_generator: ReportGenerator | None = None
    interview_service: InterviewService | None = None
    interview_use_cases: InterviewUseCases | None = None
    resume_diagnostician: "ResumeDiagnostician | None" = None
    matcher: "ResumeMatcher | None" = None
    crawler: "WebCrawler | None" = None
    speech_service: SpeechServiceInterface | None = None

    @property
    def ready(self) -> bool:
        """Required knowledge must contain evidence; speech/crawler are optional."""
        return (
            self.knowledge_index is not None
            and len(self.knowledge_index) > 0
            and all(
                dependency is not None
                for dependency in (
                    self.database,
                    self.command_repository,
                    self.session_store,
                    self.chat_memory,
                    self.knowledge_index,
                    self.knowledge_retriever,
                    self.model_gateway,
                    self.chat_service,
                    self.profile_builder,
                    self.question_generator,
                    self.answer_assessor,
                    self.report_generator,
                    self.interview_service,
                    self.interview_use_cases,
                    self.resume_diagnostician,
                    self.matcher,
                )
            )
        )


def get_services(request: Request) -> OfferPilotServices:
    """Read only the authoritative container, never legacy state mirrors."""
    return getattr(request.app.state, "offerpilot_services", None) or OfferPilotServices()
