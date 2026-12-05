"""OfferPilot FastAPI application."""

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.offerpilot.api.dependencies import OfferPilotServices
from app.offerpilot.api.errors import PrivacyRecoveryMiddleware, install_exception_handlers
from app.offerpilot.api.middleware.middleware import (
    AuthMiddleware,
    LoggingMiddleware,
    OriginPolicyMiddleware,
    RequestIDMiddleware,
    SecurityHeadersMiddleware,
)
from app.offerpilot.api.routers import auxiliary, health, interview, knowledge, session, speech
from app.offerpilot.application.use_cases import InterviewUseCases
from app.offerpilot.chat import ChatService
from app.offerpilot.config.settings import OfferPilotSettings, get_settings
from app.offerpilot.crawler import SafeFetcher, WebCrawler
from app.offerpilot.domain.interview.service import InterviewService
from app.offerpilot.domain.session.memory import ChatMemory
from app.offerpilot.domain.session.store import SessionStore
from app.offerpilot.infrastructure.knowledge import InterviewKnowledgeRetriever, KnowledgeIndex
from app.offerpilot.infrastructure.persistence.commands import CommandRepository
from app.offerpilot.infrastructure.persistence.sqlite_store import SQLiteInterviewStore
from app.offerpilot.infrastructure.speech.speech_service import SpeechProvider, SpeechServiceFactory, SpeechServiceInterface
from app.offerpilot.interview import AnswerAssessor, ProfileBuilder, QuestionGenerator, ReportGenerator
from app.offerpilot.interview.ids import IDGenerator
from app.offerpilot.job_match import ResumeMatcher
from app.offerpilot.model_gateway import OfferPilotModelGateway
from app.offerpilot.resume_diagnosis import ResumeDiagnostician

logger = logging.getLogger(__name__)
KNOWLEDGE_DIR = Path(__file__).resolve().parents[3] / "knowledge"
_LEGACY_FIELDS = ("settings", "interview_use_cases", "session_store", "chat_memory", "knowledge_index", "speech_service")


async def _release_services(app: FastAPI, gateway: OfferPilotModelGateway | None) -> None:
    tasks = getattr(app.state, "interview_tasks", set())
    try:
        # Admission is closed; every accepted command has its own deadline.
        # Collect every outcome without imposing the shutdown parent's lifetime.
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
    finally:
        tasks.clear()
        app.state.offerpilot_services = None
        for name in (*_LEGACY_FIELDS, "model_client"):
            setattr(app.state, name, None)
        if gateway is not None:
            await gateway.aclose()
        logger.info("OfferPilot application references released")


async def _shutdown(app: FastAPI, gateway: OfferPilotModelGateway | None) -> None:
    app.state.interview_closing = True
    cleanup = asyncio.create_task(_release_services(app, gateway), name="offerpilot-shutdown")
    cancelled = False
    while not cleanup.done():
        try:
            await asyncio.shield(cleanup)
        except asyncio.CancelledError:
            # Repeated cancellation must not cancel commands or skip cleanup.
            cancelled = True
        except Exception:
            break  # Retrieve cleanup failure below, preserving parent cancellation.
    try:
        cleanup.result()
    finally:
        if cancelled:
            raise asyncio.CancelledError


def _speech_service(settings: OfferPilotSettings) -> SpeechServiceInterface | None:
    """Create speech only when the selected provider has complete credentials."""
    if settings.offerpilot_speech_provider == "xunfei":
        if not all((settings.xunfei_app_id, settings.xunfei_api_key, settings.xunfei_api_secret)):
            return None
        return SpeechServiceFactory.create(
            SpeechProvider.XUNFEI,
            app_id=settings.xunfei_app_id,
            api_key=settings.xunfei_api_key,
            api_secret=settings.xunfei_api_secret,
            default_voice=settings.xunfei_tts_voice,
        )
    if settings.offerpilot_speech_provider == "mimo":
        if not settings.mimo_api_key:
            return None
        return SpeechServiceFactory.create(
            SpeechProvider.MIMO,
            api_key=settings.mimo_api_key,
            base_url=settings.mimo_base_url,
            asr_model=settings.mimo_asr_model,
            tts_model=settings.mimo_tts_model,
            tts_voice=settings.mimo_tts_voice,
        )
    raise ValueError("Speech configuration failed")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Validate local configuration before publishing one service snapshot."""
    gateway = None
    stage = "settings"
    try:
        try:
            settings = get_settings()
            stage = "database"
            database = SQLiteInterviewStore(settings.offerpilot_db_path)
            command_repository = CommandRepository(settings.offerpilot_db_path)
            stage = "knowledge"
            knowledge_index = KnowledgeIndex.load(str(KNOWLEDGE_DIR), strict=True)
            knowledge_retriever = InterviewKnowledgeRetriever(knowledge_index)
            stage = "model"
            gateway = OfferPilotModelGateway(default_model=settings.offerpilot_default_model, max_concurrent=settings.offerpilot_model_max_concurrent)
            await gateway.initialize()
            stage = "speech"
            speech_service = _speech_service(settings)
            stage = "chat"
            session_store = SessionStore()
            chat_memory = ChatMemory(max_messages=40)
            chat_service = ChatService(gateway, session_store, chat_memory)
            stage = "resume"
            resume_diagnostician = ResumeDiagnostician(gateway)
            stage = "matcher"
            matcher = ResumeMatcher(gateway)
            stage = "crawler"
            crawler = WebCrawler(SafeFetcher(), gateway=gateway)
            stage = "interview"
            profile_builder = ProfileBuilder(gateway, knowledge_retriever)
            question_generator = QuestionGenerator(gateway, knowledge_retriever)
            answer_assessor = AnswerAssessor(gateway, knowledge_retriever)
            report_generator = ReportGenerator(gateway, database, retriever=knowledge_retriever)
            id_generator = IDGenerator()
            interview_service = InterviewService(profile_builder, question_generator, answer_assessor, report_generator, id_generator)
            interview_use_cases = InterviewUseCases(interview_service, database, command_repository, id_generator, default_model=settings.offerpilot_default_model, knowledge_retriever=knowledge_retriever)
            services = OfferPilotServices(
                settings=settings,
                database=database,
                command_repository=command_repository,
                session_store=session_store,
                chat_memory=chat_memory,
                chat_service=chat_service,
                resume_diagnostician=resume_diagnostician,
                matcher=matcher,
                crawler=crawler,
                knowledge_index=knowledge_index,
                knowledge_retriever=knowledge_retriever,
                model_gateway=gateway,
                speech_service=speech_service,
                profile_builder=profile_builder,
                question_generator=question_generator,
                answer_assessor=answer_assessor,
                report_generator=report_generator,
                interview_service=interview_service,
                interview_use_cases=interview_use_cases,
            )
        except Exception:
            # Uvicorn logs startup exceptions; never attach private configuration
            # or raw provider exceptions to the public startup failure.
            raise RuntimeError(f"OfferPilot {stage} configuration failed") from None

        app.state.offerpilot_services = services
        app.state.interview_closing = False
        for name in _LEGACY_FIELDS:
            setattr(app.state, name, getattr(services, name))
        app.state.model_client = gateway
        logger.info("OfferPilot local dependencies initialized")
        yield
    finally:
        await _shutdown(app, gateway)


def create_app() -> FastAPI:
    """Create and configure the FastAPI application."""
    try:
        settings = get_settings()
    except Exception:
        raise RuntimeError("OfferPilot settings configuration failed") from None

    app = FastAPI(
        title="OfferPilot API",
        description="AI-powered technical interview coaching (Python backend)",
        version="0.4.2",
        lifespan=lifespan,
    )
    app.state.interview_tasks = set()
    app.state.interview_closing = False
    install_exception_handlers(app)
    app.add_middleware(AuthMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.offerpilot_allowed_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Content-Type", "Authorization", "X-File-Name", "X-Request-ID"],
    )
    app.add_middleware(OriginPolicyMiddleware, allowed_origins=settings.offerpilot_allowed_origins)
    app.add_middleware(SecurityHeadersMiddleware)
    app.add_middleware(LoggingMiddleware)
    app.add_middleware(RequestIDMiddleware)
    # Keep recovery outside all user middleware, including streaming failures.
    app.add_middleware(PrivacyRecoveryMiddleware)
    app.include_router(health.router)
    app.include_router(session.router, prefix="/api")
    app.include_router(speech.router, prefix="/api")
    app.include_router(knowledge.router, prefix="/api")
    app.include_router(interview.router, prefix="/api")
    app.include_router(auxiliary.router, prefix="/api")
    return app


app = create_app()


if __name__ == "__main__":
    import uvicorn

    settings = get_settings()
    uvicorn.run("app.offerpilot.api.app:app", host=settings.offerpilot_host, port=settings.offerpilot_port, reload=True)
