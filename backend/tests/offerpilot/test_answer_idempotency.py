"""Real SQLite answer commits, replay and competing application instances."""

import asyncio
import multiprocessing
import os
import sqlite3
import threading
from dataclasses import replace

import pytest

from app.offerpilot.application.dto import AnswerRequest
from app.offerpilot.application.use_cases import InterviewUseCases
from app.offerpilot.domain.interview.entities import AnswerPayload
from app.offerpilot.domain.interview.errors import DomainError
from app.offerpilot.domain.interview.service import InterviewService
from app.offerpilot.domain.interview.value_objects import InputMode
from app.offerpilot.infrastructure.persistence.commands import CommandRepository, CommandSpec, compute_request_hash
from app.offerpilot.infrastructure.persistence.sqlite_store import SQLiteInterviewStore
from app.offerpilot.interview.ids import IDGenerator

from .test_interview_policy import assessment, session


class FixturePlanner:
    async def plan(self, current):
        from types import SimpleNamespace

        return SimpleNamespace(coverage_point_id=current.profile.coverage[0].id, reason="Fixture target")


class Assessor:
    def __init__(self):
        self.calls = 0
        self.started = asyncio.Event()
        self.release = None

    async def assess(self, context):
        self.calls += 1
        self.started.set()
        if self.release is not None:
            await self.release.wait()
        return assessment(strengths=["Explained tradeoffs"])


async def fixture_at(path, *, create=True):
    store = SQLiteInterviewStore(str(path))
    if create:
        initial = session()
        initial.config.question_count = 1
        await store.create(initial)
    assessor = Assessor()
    service = InterviewService(None, None, assessor, None, IDGenerator(), FixturePlanner())
    commands = CommandRepository(str(path))
    use_cases = InterviewUseCases(service, store, commands, IDGenerator())
    return use_cases, assessor


def answer_request(**changes):
    return replace(AnswerRequest("answer", "interview-1", "question-1", "answer-1", {"text": "candidate private answer", "inputMode": "text", "durationMs": 123}), **changes)


def test_identical_answer_replay_does_not_call_assessor_twice(tmp_path):
    async def run():
        use_cases, assessor = await fixture_at(tmp_path / "answers.db")
        first = await use_cases.answer(answer_request())
        second = await use_cases.answer(answer_request(answer={"durationMs": 123, "inputMode": "text", "text": "candidate private answer"}))
        assert first == second
        assert assessor.calls == 1
        assert len((await use_cases.repository.load("interview-1")).answers) == 1

    asyncio.run(run())


@pytest.mark.parametrize("changes", [{"answer": {"text": "different"}}, {"question_id": "different-question"}])
def test_reused_answer_id_with_different_body_conflicts(tmp_path, changes):
    async def run():
        use_cases, assessor = await fixture_at(tmp_path / "answers.db")
        await use_cases.answer(answer_request())
        with pytest.raises(DomainError) as error:
            await use_cases.answer(answer_request(**changes))
        assert error.value.http_status == 409
        assert assessor.calls == 1

    asyncio.run(run())


def test_concurrent_duplicates_replay_one_committed_result(tmp_path):
    async def run():
        use_cases, assessor = await fixture_at(tmp_path / "answers.db")
        assessor.release = asyncio.Event()
        first_task = asyncio.create_task(use_cases.answer(answer_request()))
        await assessor.started.wait()
        second_task = asyncio.create_task(use_cases.answer(answer_request()))
        await asyncio.sleep(0)
        assert not second_task.done()
        assessor.release.set()
        first, second = await asyncio.gather(first_task, second_task)
        assert first == second
        assert assessor.calls == 1

    asyncio.run(run())


def test_second_application_instance_cannot_execute_running_command(tmp_path):
    async def run():
        path = tmp_path / "answers.db"
        first, assessor = await fixture_at(path)
        second, other_assessor = await fixture_at(path, create=False)
        assessor.release = asyncio.Event()
        pending = asyncio.create_task(first.answer(answer_request()))
        await assessor.started.wait()
        try:
            with pytest.raises(DomainError) as error:
                await second.answer(answer_request())
            assert error.value.http_status == 503
            assert other_assessor.calls == 0
        finally:
            assessor.release.set()
            response = await pending
        assert await second.answer(answer_request()) == response
        assert other_assessor.calls == 0

    asyncio.run(run())


@pytest.mark.parametrize("table,operation", [("interview_sessions", "UPDATE"), ("interview_session_cursors", "INSERT"), ("interview_session_events", "INSERT"), ("interview_commands", "UPDATE")])
def test_failed_answer_commit_rolls_back_snapshot_events_cursor_and_result(tmp_path, table, operation):
    async def run():
        path = tmp_path / "answers.db"
        use_cases, _ = await fixture_at(path)
        initial = await use_cases.repository.load("interview-1")
        commands = use_cases.command_repository
        command, _ = await commands.create_or_get(CommandSpec("cmd-1", "", initial.id, "answer", "answer-1", "question-1", "hash"))
        await commands.transition(command.id, "pending", "running")
        updated, _ = await use_cases.service.answer(initial, "question-1", AnswerPayload("candidate", InputMode.TEXT))
        with sqlite3.connect(path) as conn:
            conn.execute(f"CREATE TRIGGER fail_commit BEFORE {operation} ON {table} BEGIN SELECT RAISE(ABORT, 'PRIVATE_DATABASE_ERROR'); END")
        with pytest.raises(DomainError) as error:
            await use_cases.repository.commit_answer(updated, 1, command.id, {"state": "completed"})
        assert "PRIVATE_DATABASE_ERROR" not in str(error.value)
        loaded = await use_cases.repository.load("interview-1")
        assert loaded.version == 1 and loaded.answers == []
        assert (await commands.get(command.id)).status == "running"
        with sqlite3.connect(path) as conn:
            assert conn.execute("SELECT count(*) FROM interview_session_events").fetchone()[0] == 0
            assert conn.execute("SELECT count(*) FROM interview_session_cursors").fetchone()[0] == 0

    asyncio.run(run())


def test_different_answer_key_for_same_question_is_stable_conflict(tmp_path):
    async def run():
        use_cases, assessor = await fixture_at(tmp_path / "answers.db")
        await use_cases.answer(answer_request())
        with pytest.raises(DomainError) as error:
            await use_cases.answer(answer_request(client_answer_id="another"))
        assert error.value.http_status == 409
        assert assessor.calls == 1

    asyncio.run(run())


def test_running_command_after_process_loss_is_never_silently_reexecuted(tmp_path):
    async def run():
        path = tmp_path / "answers.db"
        use_cases, _ = await fixture_at(path)
        request = answer_request()
        fingerprint = compute_request_hash({"action": "answer", "interviewId": request.interview_id, "questionId": request.question_id, "answer": request.answer})
        await use_cases.command_repository.create_or_get(CommandSpec("lost-process", "", request.interview_id, "answer", request.client_answer_id, request.question_id, fingerprint))
        await use_cases.command_repository.transition("lost-process", "pending", "running")
        rebuilt, assessor = await fixture_at(path, create=False)
        with pytest.raises(DomainError) as error:
            await rebuilt.answer(request)
        assert error.value.http_status == 503
        assert assessor.calls == 0
        loaded = await rebuilt.repository.load(request.interview_id)
        assert loaded.version == 1 and loaded.answers == []

    asyncio.run(run())


def test_failed_command_can_retry_same_request_after_rolled_back_commit(tmp_path):
    async def run():
        path = tmp_path / "answers.db"
        use_cases, assessor = await fixture_at(path)
        with sqlite3.connect(path) as conn:
            conn.execute("CREATE TRIGGER fail_success BEFORE UPDATE ON interview_commands WHEN NEW.status = 'succeeded' BEGIN SELECT RAISE(ABORT, 'PRIVATE_TRIGGER_FAILURE'); END")
        with pytest.raises(DomainError) as error:
            await use_cases.answer(answer_request())
        assert "PRIVATE_TRIGGER_FAILURE" not in str(error.value)
        assert (await use_cases.repository.load("interview-1")).answers == []
        with sqlite3.connect(path) as conn:
            assert conn.execute("SELECT status FROM interview_commands").fetchone()[0] == "failed"
            assert conn.execute("SELECT count(*) FROM interview_session_events WHERE event_type = 'answer.committed'").fetchone()[0] == 0
            conn.execute("DROP TRIGGER fail_success")
        rebuilt, retry_assessor = await fixture_at(path, create=False)
        result = await rebuilt.answer(answer_request())
        assert result.report_ready is True
        assert await rebuilt.answer(answer_request()) == result
        assert assessor.calls == retry_assessor.calls == 1

    asyncio.run(run())


@pytest.mark.parametrize("version,command_status", [(99, "running"), (1, "pending")])
def test_atomic_commit_rejects_stale_version_or_unclaimed_command(tmp_path, version, command_status):
    async def run():
        path = tmp_path / "answers.db"
        use_cases, _ = await fixture_at(path)
        command, _ = await use_cases.command_repository.create_or_get(CommandSpec("cmd-1", "", "interview-1", "answer", "answer-1", "question-1", "hash"))
        if command_status == "running":
            await use_cases.command_repository.transition(command.id, "pending", "running")
        updated, _ = await use_cases.service.answer(await use_cases.repository.load("interview-1"), "question-1", AnswerPayload("candidate", InputMode.TEXT))
        updated.version = version + 1
        with pytest.raises(DomainError) as error:
            await use_cases.repository.commit_answer(updated, version, command.id, {"state": "completed"})
        assert error.value.http_status == 409
        assert (await use_cases.repository.load("interview-1")).answers == []
        assert (await use_cases.command_repository.get(command.id)).status == command_status

    asyncio.run(run())


def test_answer_requires_durable_idempotency_instead_of_silently_saving_without_command(tmp_path):
    async def run():
        use_cases, assessor = await fixture_at(tmp_path / "answers.db")
        use_cases.command_repository = None
        with pytest.raises(DomainError) as error:
            await use_cases.answer(answer_request())
        assert error.value.http_status == 503
        assert assessor.calls == 0
        assert (await use_cases.repository.load("interview-1")).answers == []

    asyncio.run(run())


def test_missing_answer_key_is_rejected_before_assessment(tmp_path):
    async def run():
        use_cases, assessor = await fixture_at(tmp_path / "answers.db")
        with pytest.raises(DomainError) as error:
            await use_cases.answer(answer_request(client_answer_id=""))
        assert error.value.http_status == 400 and error.value.field == "clientAnswerId"
        assert assessor.calls == 0

    asyncio.run(run())


def test_answer_cancellation_releases_claim_and_keeps_snapshot_unchanged(tmp_path):
    async def run():
        path = tmp_path / "answers.db"
        use_cases, assessor = await fixture_at(path)
        assessor.release = asyncio.Event()
        pending = asyncio.create_task(use_cases.answer(answer_request()))
        await assessor.started.wait()
        pending.cancel()
        with pytest.raises(asyncio.CancelledError):
            await pending
        loaded = await use_cases.repository.load("interview-1")
        assert loaded.answers == [] and loaded.version == 1
        with sqlite3.connect(path) as conn:
            assert conn.execute("SELECT status FROM interview_commands").fetchone()[0] == "failed"
            assert [row[0] for row in conn.execute("SELECT event_type FROM interview_session_events ORDER BY sequence")] == ["answer.started", "answer.failed"]
        assessor.release = None
        assert (await use_cases.answer(answer_request())).report_ready is True

    asyncio.run(run())


def _exit_during_commit(path):
    """Real process loss after snapshot/result/event writes but before COMMIT."""

    class CrashingStore(SQLiteInterviewStore):
        @staticmethod
        def _append_event(conn, session_id, command_id, event_type, payload, now_ms):
            SQLiteInterviewStore._append_event(conn, session_id, command_id, event_type, payload, now_ms)
            os._exit(71)

    async def run():
        store = CrashingStore(path)
        updated = await store.load("interview-1")
        updated.version += 1
        # Commit scope requires the accepted question, as in a normal service run.
        from datetime import datetime

        from app.offerpilot.domain.interview.entities import AnswerRecord

        updated.answers.append(AnswerRecord(updated.current_question, AnswerPayload("candidate", InputMode.TEXT), assessment(), datetime.now()))
        await store.commit_answer(updated, 1, "crash-command", {"state": "completed"})

    asyncio.run(run())


def test_process_exit_before_sqlite_commit_recovers_original_snapshot_command_and_cursor(tmp_path):
    path = tmp_path / "process-crash.db"

    async def prepare():
        use_cases, _ = await fixture_at(path)
        await use_cases.command_repository.create_or_get(CommandSpec("crash-command", "", "interview-1", "answer", "answer-1", "question-1", "hash"))
        await use_cases.command_repository.transition("crash-command", "pending", "running")
        await use_cases.repository.append_answer_event("interview-1", "crash-command", "answer.started", "question-1")

    asyncio.run(prepare())
    process = multiprocessing.get_context("fork").Process(target=_exit_during_commit, args=(str(path),))
    process.start()
    process.join(timeout=10)
    try:
        assert process.exitcode == 71
    finally:
        if process.is_alive():
            process.terminate()
            process.join(timeout=5)

    async def recover():
        rebuilt, _ = await fixture_at(path, create=False)
        session = await rebuilt.repository.load("interview-1")
        assert session.version == 1 and session.answers == []
        command = await rebuilt.command_repository.get("crash-command")
        assert command.status == "running" and command.result is None
        page = await rebuilt.events("interview-1")
        assert page["nextSequence"] == 1 and [event["type"] for event in page["events"]] == ["answer.started"]
        with sqlite3.connect(path) as conn:
            assert conn.execute("SELECT last_sequence FROM interview_session_cursors").fetchone()[0] == 1

    asyncio.run(recover())


async def legacy_fixture(path, status, *, request=None):
    use_cases, assessor = await fixture_at(path)
    current = await use_cases.repository.load("interview-1")
    current.client_session_id = "historical-client"
    current.version += 1
    await use_cases.repository.save(current, 1)
    request = request or answer_request()
    fingerprint = compute_request_hash({"action": "answer", "interviewId": request.interview_id, "questionId": request.question_id, "answer": request.answer})
    await use_cases.command_repository.create_or_get(CommandSpec("historical-command", "", request.interview_id, "answer", request.client_answer_id, request.question_id, fingerprint))
    if status != "pending":
        await use_cases.command_repository.transition("historical-command", "pending", "running")
    if status in {"succeeded", "failed"}:
        await use_cases.command_repository.transition(
            "historical-command",
            "running",
            status,
            result={
                "interviewId": "interview-1",
                "state": "completed",
                "feedback": {"summary": "historic response"},
                "nextQuestion": None,
                "progress": {"answered": 1},
                "reportReady": True,
            }
            if status == "succeeded"
            else None,
            error={"type": "unavailable"} if status == "failed" else None,
        )
    return use_cases, assessor


@pytest.mark.parametrize("status", ["succeeded", "running", "failed"])
def test_legacy_empty_principal_preserves_command_identity_and_status(tmp_path, status):
    async def run():
        path = tmp_path / "legacy.db"
        use_cases, assessor = await legacy_fixture(path, status)
        with sqlite3.connect(path) as conn:
            before = conn.execute("SELECT id, request_hash, status, result_json, error_json, created_at_ms, updated_at_ms FROM interview_commands").fetchone()
        if status == "running":
            with pytest.raises(DomainError) as error:
                await use_cases.answer(answer_request())
            assert error.value.http_status == 503
        else:
            result = await use_cases.answer(answer_request())
            assert result.report_ready is True
            if status == "succeeded":
                assert result.feedback == {"summary": "historic response"}
        assert assessor.calls == (1 if status == "failed" else 0)
        with sqlite3.connect(path) as conn:
            rows = conn.execute("SELECT id, principal_id, status FROM interview_commands").fetchall()
            assert rows == [("historical-command", "historical-client", "running" if status == "running" else "succeeded")]
            if status in {"succeeded", "running"}:
                assert conn.execute("SELECT id, request_hash, status, result_json, error_json, created_at_ms, updated_at_ms FROM interview_commands").fetchone() == before

    asyncio.run(run())


@pytest.mark.parametrize("status", ["succeeded", "running", "failed"])
def test_legacy_empty_principal_changed_hash_conflicts_without_new_command(tmp_path, status):
    async def run():
        path = tmp_path / "legacy.db"
        use_cases, assessor = await legacy_fixture(path, status)
        with pytest.raises(DomainError) as error:
            await use_cases.answer(answer_request(answer={"text": "changed", "inputMode": "text", "durationMs": 123}))
        assert error.value.http_status == 409 and assessor.calls == 0
        with sqlite3.connect(path) as conn:
            assert conn.execute("SELECT id, principal_id, status FROM interview_commands").fetchall() == [("historical-command", "", status)]

    asyncio.run(run())


@pytest.mark.parametrize("status", ["succeeded", "running", "failed"])
def test_two_instances_share_one_upgraded_legacy_command(tmp_path, status):
    async def run():
        path = tmp_path / "legacy.db"
        first, assessor = await legacy_fixture(path, status)
        second, other_assessor = await fixture_at(path, create=False)
        if status == "failed":
            assessor.release = asyncio.Event()
            pending = asyncio.create_task(first.answer(answer_request()))
            await assessor.started.wait()
            try:
                with pytest.raises(DomainError) as error:
                    await second.answer(answer_request())
                assert error.value.http_status == 503 and other_assessor.calls == 0
            finally:
                assessor.release.set()
                result = await pending
            assert await second.answer(answer_request()) == result
        else:
            results = await asyncio.gather(first.answer(answer_request()), second.answer(answer_request()), return_exceptions=True)
            if status == "running":
                assert all(isinstance(item, DomainError) and item.http_status == 503 for item in results)
            else:
                assert results[0] == results[1] and results[0].feedback == {"summary": "historic response"}
        assert assessor.calls == (1 if status == "failed" else 0) and other_assessor.calls == 0
        with sqlite3.connect(path) as conn:
            assert conn.execute("SELECT count(*) FROM interview_commands").fetchone()[0] == 1

    asyncio.run(run())


def test_legacy_and_target_key_collision_fails_deterministically_without_mutation(tmp_path):
    async def run():
        path = tmp_path / "legacy.db"
        use_cases, assessor = await legacy_fixture(path, "succeeded")
        with sqlite3.connect(path) as conn:
            conn.execute("""INSERT INTO interview_commands SELECT 'conflicting-scoped-command', 'historical-client', session_id, action,
                idempotency_key, subject_id, request_hash, status, result_json, error_json, created_at_ms, updated_at_ms
                FROM interview_commands WHERE id = 'historical-command'""")
            before = conn.execute("SELECT * FROM interview_commands ORDER BY id").fetchall()
        with pytest.raises(DomainError) as error:
            await use_cases.answer(answer_request())
        assert error.value.http_status == 409 and assessor.calls == 0
        with sqlite3.connect(path) as conn:
            assert conn.execute("SELECT * FROM interview_commands ORDER BY id").fetchall() == before

    asyncio.run(run())


@pytest.mark.parametrize(
    "first,second",
    [
        ({"text": "Unicode 回答 🦌", "inputMode": "text"}, {"durationMs": 0, "text": "Unicode 回答 🦌", "inputMode": "text"}),
        ({"text": "Unicode 回答 🦌"}, {"inputMode": "text", "text": "Unicode 回答 🦌", "durationMs": 0}),
        ({"durationMs": 0, "text": "Unicode 回答 🦌", "inputMode": "text"}, {"text": "Unicode 回答 🦌"}),
    ],
)
def test_typed_default_equivalent_answers_replay_after_restart(tmp_path, first, second):
    async def run():
        path = tmp_path / "canonical.db"
        use_cases, assessor = await fixture_at(path)
        result = await use_cases.answer(answer_request(answer=first))
        rebuilt, other_assessor = await fixture_at(path, create=False)
        assert await rebuilt.answer(answer_request(answer=second)) == result
        assert assessor.calls == 1 and other_assessor.calls == 0
        payload = (await rebuilt.repository.load("interview-1")).answers[0].answer
        assert (payload.text, payload.input_mode.value, payload.duration_ms) == ("Unicode 回答 🦌", "text", 0)

    asyncio.run(run())


@pytest.mark.parametrize("changes", [{"text": "changed"}, {"inputMode": "voice"}, {"durationMs": 1}, {"text": " Unicode 回答 🦌 "}])
def test_typed_answer_real_changes_conflict(tmp_path, changes):
    async def run():
        use_cases, assessor = await fixture_at(tmp_path / "canonical.db")
        original = {"text": "Unicode 回答 🦌", "inputMode": "text", "durationMs": 0}
        await use_cases.answer(answer_request(answer=original))
        with pytest.raises(DomainError) as error:
            await use_cases.answer(answer_request(answer={**original, **changes}))
        assert error.value.http_status == 409 and assessor.calls == 1

    asyncio.run(run())


@pytest.mark.parametrize("omitted_defaults", [False, True])
def test_parallel_connections_atomically_upgrade_same_legacy_key(tmp_path, omitted_defaults):
    path = tmp_path / "parallel-legacy.db"
    historical = {"text": "parallel answer"} if omitted_defaults else answer_request().answer
    canonical = {"text": "parallel answer", "inputMode": "text", "durationMs": 0} if omitted_defaults else historical
    asyncio.run(legacy_fixture(path, "running", request=answer_request(answer=historical)))
    envelope = {"action": "answer", "interviewId": "interview-1", "questionId": "question-1"}
    fingerprint = compute_request_hash({**envelope, "answer": canonical})
    aliases = (compute_request_hash({**envelope, "answer": historical}),) if omitted_defaults else ()
    barrier = threading.Barrier(2)

    def resolve(index):
        repository = CommandRepository(str(path))
        barrier.wait(timeout=5)
        return asyncio.run(repository.create_or_get(CommandSpec("new-" + str(index), "historical-client", "interview-1", "answer", "answer-1", "question-1", fingerprint, aliases)))

    async def run():
        first, second = await asyncio.gather(asyncio.to_thread(resolve, 1), asyncio.to_thread(resolve, 2))
        assert first[0].id == second[0].id == "historical-command"
        assert first[0].status == second[0].status == "running"
        assert first[1] is second[1] is False
        with sqlite3.connect(path) as conn:
            assert conn.execute("SELECT id, principal_id, request_hash FROM interview_commands").fetchall() == [("historical-command", "historical-client", fingerprint)]

    asyncio.run(run())


@pytest.mark.parametrize("omitted_defaults", [False, True])
def test_legacy_scope_migration_failure_preserves_entire_record(tmp_path, omitted_defaults):
    async def run():
        path = tmp_path / "legacy.db"
        historical = {"text": "candidate private answer"} if omitted_defaults else answer_request().answer
        incoming = {**historical, "inputMode": "text", "durationMs": 0} if omitted_defaults else historical
        use_cases, assessor = await legacy_fixture(path, "succeeded", request=answer_request(answer=historical))
        with sqlite3.connect(path) as conn:
            before = conn.execute("SELECT * FROM interview_commands").fetchall()
            conn.execute("CREATE TRIGGER fail_migration BEFORE UPDATE OF principal_id ON interview_commands BEGIN SELECT RAISE(ABORT, 'PRIVATE_MIGRATION_FAILURE'); END")
        with pytest.raises(DomainError) as error:
            await use_cases.answer(answer_request(answer=incoming))
        assert error.value.http_status == 409 and "PRIVATE_MIGRATION_FAILURE" not in str(error.value)
        assert assessor.calls == 0
        with sqlite3.connect(path) as conn:
            assert conn.execute("SELECT * FROM interview_commands").fetchall() == before

    asyncio.run(run())


@pytest.mark.parametrize(
    "data,field",
    [
        ({"text": " "}, "answer.text"),
        ({"text": "answer", "inputMode": ""}, "answer.inputMode"),
        ({"text": "answer", "durationMs": -1}, "answer.durationMs"),
        ({"text": "answer", "durationMs": 0.0}, "answer.durationMs"),
        ({"text": "answer", "durationMs": True}, "answer.durationMs"),
    ],
)
def test_canonical_answer_validation_precedes_claim_and_model(tmp_path, data, field):
    async def run():
        path = tmp_path / "canonical.db"
        use_cases, assessor = await fixture_at(path)
        with pytest.raises(DomainError) as error:
            await use_cases.answer(answer_request(answer=data))
        assert error.value.http_status == 400 and error.value.field == field
        assert assessor.calls == 0
        with sqlite3.connect(path) as conn:
            assert conn.execute("SELECT count(*) FROM interview_commands").fetchone()[0] == 0

    asyncio.run(run())


@pytest.mark.parametrize("status", ["succeeded", "running", "failed"])
@pytest.mark.parametrize("omit", [("inputMode",), ("durationMs",), ("inputMode", "durationMs")])
@pytest.mark.parametrize("reverse", [False, True])
def test_legacy_raw_default_hash_upgrades_to_canonical_in_either_direction(tmp_path, status, omit, reverse):
    async def run():
        path = tmp_path / "legacy-defaults.db"
        explicit = {"text": "历史 Unicode 回答 🦌", "inputMode": "text", "durationMs": 0}
        omitted = {key: value for key, value in explicit.items() if key not in omit}
        historical, incoming = (explicit, omitted) if reverse else (omitted, explicit)
        use_cases, assessor = await legacy_fixture(path, status, request=answer_request(answer=historical))
        with sqlite3.connect(path) as conn:
            before = conn.execute("SELECT id, status, result_json, error_json, created_at_ms, updated_at_ms FROM interview_commands").fetchone()
        if status == "running":
            with pytest.raises(DomainError) as error:
                await use_cases.answer(answer_request(answer=incoming))
            assert error.value.http_status == 503
        else:
            response = await use_cases.answer(answer_request(answer=incoming))
            if status == "succeeded":
                assert response.feedback == {"summary": "historic response"}
            rebuilt, other_assessor = await fixture_at(path, create=False)
            assert await rebuilt.answer(answer_request(answer=omitted)) == response
            assert await rebuilt.answer(answer_request(answer=explicit)) == response
            assert other_assessor.calls == 0
        assert assessor.calls == (1 if status == "failed" else 0)
        canonical = compute_request_hash({"action": "answer", "interviewId": "interview-1", "questionId": "question-1", "answer": explicit})
        with sqlite3.connect(path) as conn:
            assert conn.execute("SELECT id, principal_id, request_hash FROM interview_commands").fetchall() == [("historical-command", "historical-client", canonical)]
            if status in {"succeeded", "running"}:
                assert conn.execute("SELECT id, status, result_json, error_json, created_at_ms, updated_at_ms FROM interview_commands").fetchone() == before

    asyncio.run(run())


@pytest.mark.parametrize("status", ["succeeded", "running", "failed"])
@pytest.mark.parametrize("changes", [{"inputMode": "voice"}, {"durationMs": 1}, {"text": " historical answer "}])
def test_legacy_aliases_never_omit_nondefaults_or_normalize_text(tmp_path, status, changes):
    async def run():
        path = tmp_path / "legacy-nondefaults.db"
        historical = {"text": "historical answer"}
        incoming = {**historical, "inputMode": "text", "durationMs": 0, **changes}
        use_cases, assessor = await legacy_fixture(path, status, request=answer_request(answer=historical))
        with sqlite3.connect(path) as conn:
            before = conn.execute("SELECT * FROM interview_commands").fetchall()
        with pytest.raises(DomainError) as error:
            await use_cases.answer(answer_request(answer=incoming))
        assert error.value.http_status == 409 and assessor.calls == 0
        with sqlite3.connect(path) as conn:
            assert conn.execute("SELECT * FROM interview_commands").fetchall() == before

    asyncio.run(run())


@pytest.mark.parametrize("target_principal", ["", "historical-client"])
def test_legacy_hash_aliases_are_only_accepted_for_empty_principal_rows(tmp_path, target_principal):
    async def run():
        path = tmp_path / "legacy-hash-scope.db"
        historical = {"text": "historical answer"}
        explicit = {**historical, "inputMode": "text", "durationMs": 0}
        use_cases, assessor = await legacy_fixture(path, "succeeded", request=answer_request(answer=historical))
        current = await use_cases.repository.load("interview-1")
        current.client_session_id = target_principal
        current.version += 1
        await use_cases.repository.save(current, 2)
        with sqlite3.connect(path) as conn:
            conn.execute("UPDATE interview_commands SET principal_id = ?", (target_principal,))
            before = conn.execute("SELECT * FROM interview_commands").fetchall()
        if target_principal:
            with pytest.raises(DomainError) as error:
                await use_cases.answer(answer_request(answer=explicit))
            assert error.value.http_status == 409
            with sqlite3.connect(path) as conn:
                assert conn.execute("SELECT * FROM interview_commands").fetchall() == before
        else:
            result = await use_cases.answer(answer_request(answer=explicit))
            assert result.feedback == {"summary": "historic response"}
            canonical = compute_request_hash({"action": "answer", "interviewId": "interview-1", "questionId": "question-1", "answer": explicit})
            with sqlite3.connect(path) as conn:
                after = conn.execute("SELECT * FROM interview_commands").fetchall()
                assert len(after) == 1 and after[0][1] == "" and after[0][6] == canonical
                assert after[0][:6] == before[0][:6] and after[0][7:] == before[0][7:]
        assert assessor.calls == 0

    asyncio.run(run())


def test_concurrent_instances_upgrade_legacy_omitted_defaults_then_execute_once(tmp_path):
    async def run():
        path = tmp_path / "legacy-defaults.db"
        omitted = {"text": "历史回答"}
        explicit = {"text": "历史回答", "inputMode": "text", "durationMs": 0}
        first, assessor = await legacy_fixture(path, "failed", request=answer_request(answer=omitted))
        second, other_assessor = await fixture_at(path, create=False)
        assessor.release = asyncio.Event()
        pending = asyncio.create_task(first.answer(answer_request(answer=explicit)))
        # A failed upgrade must surface without hanging this regression test.
        waiting = asyncio.create_task(assessor.started.wait())
        done, _ = await asyncio.wait([pending, waiting], return_when=asyncio.FIRST_COMPLETED, timeout=5)
        try:
            assert waiting in done, "legacy default hash rejected before assessment"
            with pytest.raises(DomainError) as error:
                await second.answer(answer_request(answer=omitted))
            assert error.value.http_status == 503 and other_assessor.calls == 0
        finally:
            assessor.release.set()
            waiting.cancel()
            await asyncio.gather(waiting, return_exceptions=True)
            result = await pending
        assert await second.answer(answer_request(answer=explicit)) == result
        assert assessor.calls == 1 and other_assessor.calls == 0
        with sqlite3.connect(path) as conn:
            assert conn.execute("SELECT count(*) FROM interview_commands").fetchone()[0] == 1

    asyncio.run(run())
