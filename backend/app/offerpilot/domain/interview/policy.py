"""Policy-based question adaptation logic."""

from dataclasses import replace

from app.offerpilot.domain.interview.entities import Assessment, InterviewSession, PolicyDecision, Question
from app.offerpilot.domain.interview.value_objects import ClaimVerdict, Difficulty, Focus, PolicyAction
from app.offerpilot.domain.shared.types import SourceKind


def normalize_assessment(assessment: Assessment) -> Assessment:
    updates = {name: min(5, max(1, getattr(assessment, name))) for name in ("correctness", "depth", "specificity", "ownership", "metrics", "tradeoffs")}
    updates.update({name: list(getattr(assessment, name) or []) for name in ("strengths", "gaps", "factual_errors", "claim_checks", "evidence_refs")})
    return replace(assessment, **updates)


def coverage_area(point) -> Focus:
    if point.area is not None:
        return point.area
    return Focus.PROJECTS if any(ref.kind == SourceKind.RESUME for ref in point.evidence_refs) else Focus.KNOWLEDGE


def choose_follow_up_axis(session: InterviewSession, assessment: Assessment, area: Focus) -> str:
    current = session.current_question
    root = current.root_id or current.id
    used = {record.decision.follow_up_axis for record in session.answers if record.decision and (record.question.root_id or record.question.id) == root}
    used.add(current.adaptation.follow_up_axis)
    candidates = (
        [("principle", assessment.correctness), ("boundary", assessment.depth), ("example", assessment.specificity)]
        if area == Focus.KNOWLEDGE
        else [("ownership", assessment.ownership), ("metrics", assessment.metrics), ("tradeoff", assessment.tradeoffs)]
    )
    for name, score in candidates:
        if score <= 2 and name not in used:
            return name
    return next((name for name, _ in candidates if name not in used), "specificity")


def derive_policy(session: InterviewSession, assessment: Assessment) -> PolicyDecision:
    current = session.current_question
    if current is None:
        raise ValueError("Current question is required")
    point = next(point for point in session.profile.coverage if point.id == current.coverage_point_id)
    area = coverage_area(point)
    depth = current.adaptation.depth
    decision = PolicyDecision(PolicyAction.ADVANCE, "", current.difficulty, current.coverage_point_id, current.root_id or current.id, follow_up_depth=depth)
    if len(session.answers) + 1 >= session.config.question_count:
        return replace(decision, action=PolicyAction.COMPLETE, reason="configured question count reached")
    if assessment.factual_errors or assessment.correctness <= 1:
        lower = {Difficulty.HARD: Difficulty.MEDIUM, Difficulty.MEDIUM: Difficulty.EASY, Difficulty.EASY: Difficulty.EASY}[current.difficulty]
        if depth < 2:
            return replace(decision, action=PolicyAction.PREREQUISITE, reason="factual error detected; verify the prerequisite before continuing", difficulty=lower, follow_up_depth=depth + 1)
        return replace(decision, reason="root follow-up limit reached after prerequisite remediation", difficulty=lower, follow_up_depth=0)
    if area == Focus.PROJECTS and any(check.verdict == ClaimVerdict.CONTRADICTED for check in assessment.claim_checks) and depth < 2:
        return replace(decision, action=PolicyAction.FOLLOW_UP, reason="answer contradicts supplied resume evidence; request reconciliation", follow_up_axis="verification", follow_up_depth=depth + 1)
    vague = min(assessment.correctness, assessment.depth, assessment.specificity) <= 2 if area == Focus.KNOWLEDGE else min(assessment.specificity, assessment.ownership, assessment.metrics, assessment.tradeoffs) <= 2
    if vague and depth < 2:
        return replace(decision, action=PolicyAction.FOLLOW_UP, reason="answer is too general; request verifiable detail", follow_up_axis=choose_follow_up_axis(session, assessment, area), follow_up_depth=depth + 1)
    strong = min(assessment.correctness, assessment.depth, assessment.specificity) >= 4 and not assessment.factual_errors
    if area == Focus.PROJECTS:
        strong = strong and assessment.ownership >= 4 and assessment.metrics >= 3 and assessment.tradeoffs >= 3
    if strong:
        raised = {Difficulty.EASY: Difficulty.MEDIUM, Difficulty.MEDIUM: Difficulty.HARD, Difficulty.HARD: Difficulty.HARD}[current.difficulty]
        return replace(decision, reason="strong answer; rotate coverage and increase difficulty", difficulty=raised, follow_up_depth=0)
    return replace(decision, reason="root follow-up limit reached; rotate coverage" if depth >= 2 else "answer is sufficient; rotate to the next coverage point", follow_up_depth=0)


def decide_next_policy(
    session: InterviewSession,
    last_question: Question | None,
    last_assessment: Assessment | None,
) -> PolicyAction:
    """
    Decide next policy action based on session state and last assessment.
    Matches Go backend policy logic.
    """
    # First question
    if last_question is None:
        return PolicyAction.INITIAL

    return derive_policy(session, normalize_assessment(last_assessment)).action
