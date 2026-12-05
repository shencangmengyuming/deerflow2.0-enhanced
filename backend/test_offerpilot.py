"""Quick test script for OfferPilot API."""

import asyncio
import sys
from pathlib import Path

# Add backend to path
backend_dir = Path(__file__).parent
sys.path.insert(0, str(backend_dir))

from app.offerpilot.application.dto import StartRequest
from app.offerpilot.application.use_cases import InterviewUseCases
from app.offerpilot.config.settings import get_settings
from app.offerpilot.domain.interview.service import InterviewService
from app.offerpilot.infrastructure.agents.stub_agents import (
    SimpleIDGenerator,
    StubAnswerAssessor,
    StubProfileBuilder,
    StubQuestionGenerator,
    StubReportGenerator,
)
from app.offerpilot.infrastructure.persistence.sqlite_store import SQLiteInterviewStore


async def test_interview_flow():
    """Test basic interview flow."""
    print("=" * 60)
    print("OfferPilot API Test")
    print("=" * 60)

    # Initialize
    settings = get_settings()
    store = SQLiteInterviewStore(settings.offerpilot_db_path)
    print(f"✓ SQLite store initialized: {settings.offerpilot_db_path}")

    # Create service
    service = InterviewService(
        profile_builder=StubProfileBuilder(),
        question_generator=StubQuestionGenerator(),
        answer_assessor=StubAnswerAssessor(),
        report_generator=StubReportGenerator(),
        id_generator=SimpleIDGenerator(),
    )
    print("✓ Interview service initialized")

    # Create use cases
    use_cases = InterviewUseCases(service=service, repository=store)
    print("✓ Use cases initialized")

    # Test Start
    print("\n--- Testing Start Interview ---")
    start_req = StartRequest(
        action="start",
        client_session_id="test_session_001",
        model="gpt-4",
        config={
            "focus": "mixed",
            "difficulty": "medium",
            "questionCount": 3,
            "language": "zh",
            "feedbackMode": "immediate",
        },
        materials={
            "jd": "Looking for a backend engineer with distributed systems experience.",
            "resume": "Worked on payment gateway with 10K QPS. Used Go, Redis, PostgreSQL.",
        },
    )

    start_resp = await use_cases.start(start_req)
    print(f"✓ Interview started: {start_resp.interview_id}")
    print(f"  State: {start_resp.state}")
    print(f"  First question: {start_resp.question['text']}")
    print(f"  Progress: {start_resp.progress}")

    # Test Answer
    print("\n--- Testing Answer Question ---")

    from app.offerpilot.application.dto import AnswerRequest

    answer_req = AnswerRequest(
        action="answer",
        interview_id=start_resp.interview_id,
        question_id=start_resp.question["id"],
        client_answer_id="ans_001",
        answer={
            "text": "我在支付网关项目中负责核心接口开发，使用 Go 语言实现了高并发处理。系统 QPS 达到 10K，P99 延迟在 50ms 以内。我主要负责接口设计、Redis 缓存优化和数据库查询优化。",
            "inputMode": "text",
        },
    )
    answer_resp = await use_cases.answer(answer_req)
    print(f"✓ Answer processed")
    print(f"  State: {answer_resp.state}")
    print(f"  Feedback score: {answer_resp.feedback['score']}")
    print(f"  Feedback verdict: {answer_resp.feedback['verdict']}")
    print(f"  Feedback summary: {answer_resp.feedback['summary']}")
    if answer_resp.next_question:
        print(f"  Next question: {answer_resp.next_question['text']}")

    print("\n" + "=" * 60)
    print("✓ All tests passed!")
    print("=" * 60)


if __name__ == "__main__":
    asyncio.run(test_interview_flow())
