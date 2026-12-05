"""Offline smoke entry point; deterministic doubles live only under tests."""

import asyncio

import pytest

from app.offerpilot.domain.interview.errors import DomainError
from app.offerpilot.infrastructure.persistence.sqlite_store import SQLiteInterviewStore


def test_interview_flow(tmp_path):
    async def run():
        store = SQLiteInterviewStore(str(tmp_path / "smoke.db"))
        with pytest.raises(DomainError) as error:
            await store.load("not-created")
        assert error.value.http_status == 404

    asyncio.run(run())
