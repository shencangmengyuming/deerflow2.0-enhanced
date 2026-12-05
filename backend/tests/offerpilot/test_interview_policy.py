"""Go policy branches; literal expectations, no provider operations."""

import asyncio
from datetime import datetime

import pytest

from app.offerpilot.domain.interview import policy
from app.offerpilot.domain.interview.entities import Assessment, ClaimCheck, CoveragePoint, InterviewConfig, InterviewSession, JDProfile, Profile, Question, QuestionAdaptation, ResumeProfile
from app.offerpilot.domain.interview.value_objects import ClaimVerdict, Difficulty, FeedbackMode, Focus, InterviewState, PolicyAction, QuestionKind
from app.offerpilot.domain.shared.types import SourceCollection
from app.offerpilot.infrastructure.persistence.sqlite_store import SQLiteInterviewStore


def session(area="knowledge", depth=0):
    point = CoveragePoint("coverage-1", "Queue", 5, [])
    point.area = Focus(area)
    question = Question("question-1", "Explain", QuestionKind.KNOWLEDGE, Difficulty.MEDIUM, point.id, [], QuestionAdaptation(PolicyAction.INITIAL, "initial", Difficulty.MEDIUM, depth=depth))
    question.root_id = "root-1"
    return InterviewSession(
        "interview-1",
        "",
        "private-alias",
        InterviewConfig(Focus(area), Difficulty.MEDIUM, 4, "zh", FeedbackMode.IMMEDIATE),
        InterviewState.AWAITING_ANSWER,
        Profile(JDProfile("Engineer", [], []), ResumeProfile([], []), [point]),
        SourceCollection({}, {}),
        [],
        question,
        1,
        datetime.now(),
        None,
        1,
    )


def assessment(**changes):
    values = dict(correctness=4, depth=4, specificity=4, ownership=4, metrics=4, tradeoffs=4)
    values.update(changes)
    return Assessment(**values)


@pytest.mark.parametrize(
    "area,depth,changes,action,axis,difficulty,next_depth",
    [
        ("knowledge", 0, {"correctness": 1}, "prerequisite", "", "easy", 1),
        ("knowledge", 0, {"factual_errors": ["error"]}, "prerequisite", "", "easy", 1),
        ("knowledge", 2, {"correctness": 1}, "advance", "", "easy", 0),
        ("knowledge", 0, {"correctness": 2}, "follow_up", "principle", "medium", 1),
        ("knowledge", 0, {"depth": 2, "ownership": 1, "metrics": 1}, "follow_up", "boundary", "medium", 1),
        ("knowledge", 0, {"specificity": 2}, "follow_up", "example", "medium", 1),
        ("knowledge", 0, {"ownership": 1, "metrics": 1}, "advance", "", "hard", 0),
        ("projects", 0, {"ownership": 1, "metrics": 1}, "follow_up", "ownership", "medium", 1),
        ("projects", 0, {"metrics": 2}, "follow_up", "metrics", "medium", 1),
        ("projects", 0, {"tradeoffs": 2}, "follow_up", "tradeoff", "medium", 1),
        ("projects", 0, {"specificity": 2}, "follow_up", "ownership", "medium", 1),
        ("projects", 0, {"depth": 2}, "advance", "", "medium", 0),
        ("projects", 2, {"ownership": 1}, "advance", "", "medium", 0),
        ("projects", 0, {"claim_checks": [ClaimCheck("claim", ClaimVerdict.CONTRADICTED, [])]}, "follow_up", "verification", "medium", 1),
        ("knowledge", 0, {"claim_checks": [ClaimCheck("claim", ClaimVerdict.CONTRADICTED, [])]}, "advance", "", "hard", 0),
    ],
)
def test_go_policy_branches(area, depth, changes, action, axis, difficulty, next_depth):
    result = policy.derive_policy(session(area, depth), assessment(**changes))
    assert (result.action.value, result.follow_up_axis, result.difficulty.value, result.follow_up_depth) == (action, axis, difficulty, next_depth)


def test_completion_counts_the_answer_being_assessed():
    current = session()
    current.config.question_count = 1
    assert policy.derive_policy(current, assessment(correctness=1)).action == PolicyAction.COMPLETE


def test_axis_rotation_avoids_current_root_used_axis():
    current = session("projects", 1)
    current.current_question.adaptation.follow_up_axis = "ownership"
    assert policy.derive_policy(current, assessment(ownership=1, metrics=1)).follow_up_axis == "metrics"


def test_normalization_matches_go_bounds_and_nil_collections():
    result = policy.normalize_assessment(assessment(correctness=0, depth=9, strengths=None, gaps=None, factual_errors=None, evidence_refs=None, claim_checks=None))
    assert (result.correctness, result.depth) == (1, 5)
    assert (result.strengths, result.gaps, result.factual_errors, result.evidence_refs, result.claim_checks) == ([], [], [], [], [])


def test_snapshot_round_trip_preserves_policy_area_and_root(tmp_path):
    async def run():
        store = SQLiteInterviewStore(str(tmp_path / "interview.db"))
        current = session("projects")
        await store.create(current)
        loaded = await store.load(current.id)
        # Losing area changes ownership follow-up into knowledge advance.
        assert getattr(loaded.profile.coverage[0], "area", None) == Focus.PROJECTS
        assert getattr(loaded.current_question, "root_id", None) == "root-1"
        assert policy.derive_policy(loaded, assessment(ownership=1)).follow_up_axis == "ownership"

    asyncio.run(run())


def test_old_snapshot_reconstructs_area_root_and_missing_decisions(tmp_path):
    from copy import deepcopy

    from app.offerpilot.domain.interview.entities import AnswerPayload, AnswerRecord
    from app.offerpilot.domain.interview.value_objects import InputMode
    from app.offerpilot.domain.shared.types import EvidenceRef, SourceKind

    store = SQLiteInterviewStore(str(tmp_path / "legacy.db"))
    current = session("projects", 1)
    refs = [EvidenceRef("resume-1", SourceKind.RESUME, "anchor-1", "chars:0-5", "Queue")]
    current.profile.coverage[0].evidence_refs = refs
    root = deepcopy(current.current_question)
    root.id = "root-question"
    root.adaptation.depth = 0
    current.current_question.adaptation.based_on_question_id = root.id
    current.current_question.adaptation.follow_up_axis = "ownership"
    current.answers = [AnswerRecord(root, AnswerPayload("answer", InputMode.TEXT), assessment(), datetime.now())]
    payload = store._session_to_dict(current)
    del payload["profile"]["coverage"][0]["area"]
    del payload["answers"][0]["question"]["rootId"]
    del payload["answers"][0]["decision"]
    del payload["currentQuestion"]["rootId"]
    loaded = store._dict_to_session(payload)
    assert loaded.profile.coverage[0].area == Focus.PROJECTS
    assert loaded.answers[0].decision is None
    assert loaded.current_question.root_id == loaded.answers[0].question.root_id == root.id
    assert policy.derive_policy(loaded, assessment(ownership=1, metrics=1)).follow_up_axis == "metrics"


def test_snapshot_preserves_recorded_same_root_axis_rotation(tmp_path):
    from copy import deepcopy

    from app.offerpilot.domain.interview.entities import AnswerPayload, AnswerRecord, PolicyDecision
    from app.offerpilot.domain.interview.value_objects import InputMode

    async def run():
        store = SQLiteInterviewStore(str(tmp_path / "decision.db"))
        current = session("projects", 1)
        root = deepcopy(current.current_question)
        root.adaptation.depth = 0
        decision = PolicyDecision(PolicyAction.FOLLOW_UP, "detail", Difficulty.MEDIUM, "coverage-1", "root-1", "ownership", 1)
        current.answers = [AnswerRecord(root, AnswerPayload("answer", InputMode.TEXT), assessment(), datetime.now(), decision)]
        await store.create(current)
        loaded = await store.load(current.id)
        assert loaded.answers[0].decision == decision
        assert policy.derive_policy(loaded, assessment(ownership=1, metrics=1)).follow_up_axis == "metrics"

    asyncio.run(run())
