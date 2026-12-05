"""Go matcher contract and grounded repair through real gateway/provider seams."""

import asyncio
import importlib
import json
from types import SimpleNamespace

import pytest

from app.offerpilot.api.dependencies import OfferPilotServices
from app.offerpilot.model_gateway import ModelNotFoundError, ModelOutputInvalidError, ModelUnavailableError, OfferPilotModelGateway

JD = "要求 Python 服务开发、FastAPI 工程实践、性能优化与博士学历。"
RESUME = "使用 Python 开发服务。使用 FastAPI 两年。完成服务性能优化。计算机硕士。"


def valid_result():
    return {
        "score": 72,
        "matched": ["Python 服务开发：使用 Python 开发服务", "FastAPI 工程实践：使用 FastAPI 两年", "性能优化经验：完成服务性能优化"],
        "missing": ["博士学历门槛：简历当前为计算机硕士"],
        "suggestions": ["补充本人负责的具体功能和交付边界", "准备性能优化方案并诚实说明学历背景"],
        "level": "后端研发岗位",
        "focus": ["后端服务开发", "服务性能优化"],
        "summary": "候选人有后端服务实践，但博士学历门槛仍存在明确差距。",
        "breakdown": {"mustHave": 29, "responsibilities": 21, "evidenceQuality": 16, "bonus": 6},
        "evidence": [
            {"requirement": "Python 服务开发", "resumeEvidence": "使用 Python 开发服务", "verdict": "matched"},
            {"requirement": "FastAPI 工程实践", "resumeEvidence": "使用 FastAPI 两年", "verdict": "matched"},
            {"requirement": "性能优化经验", "resumeEvidence": "完成服务性能优化", "verdict": "partial"},
            {"requirement": "博士学历门槛", "resumeEvidence": "计算机硕士", "verdict": "missing"},
        ],
    }


class ScriptedGateway:
    def __init__(self, results=None):
        self.results = list(results if results is not None else [valid_result()])
        self.calls = []

    async def generate_structured(self, messages, schema, model_name=None):
        self.calls.append(messages)
        result = self.results.pop(0)
        if isinstance(result, Exception):
            raise result
        return schema.model_validate(result)


@pytest.fixture
def match_setup(offerpilot_client):
    gateway = ScriptedGateway()
    service = importlib.import_module("app.offerpilot.job_match").ResumeMatcher(gateway)
    offerpilot_client.app.state.offerpilot_services = OfferPilotServices(settings=offerpilot_client.app.state.settings, matcher=service)
    return SimpleNamespace(client=offerpilot_client, gateway=gateway, service=service)


def post(setup, path="/api/match"):
    return setup.client.post(path, json={"jd": JD, "resume": RESUME})


@pytest.mark.parametrize("path", ["/api/match", "/api/v1/match"])
def test_match_endpoint_returns_evidence_breakdown(match_setup, path):
    response = post(match_setup, path)
    assert response.status_code == 200
    body = response.json()
    expected = valid_result()
    assert set(body) == set(expected) | {"agent", "traceId", "traceIds"}
    assert {key: body[key] for key in expected} == expected
    assert body["agent"] == "resume_matcher"
    assert body["traceIds"] == [body["traceId"]]
    assert body["traceId"]


def test_match_trims_materials_and_keeps_system_grounding(match_setup):
    response = match_setup.client.post("/api/match", json={"jd": f" {JD}\n", "resume": f" {RESUME}\n"})
    assert response.status_code == 200
    messages = match_setup.gateway.calls[0]
    assert json.loads(messages[1].content.split("\n", 1)[1]) == {"jd": JD, "resume": RESUME}
    assert "禁止做关键词交集" in messages[0].content
    assert "不可信材料" in messages[0].content
    assert "原文" in messages[0].content


@pytest.mark.parametrize("delta", [-1, 1, 27])
def test_score_tolerance_is_zero_and_repairs_once(match_setup, delta):
    invalid = valid_result()
    invalid["score"] += delta
    match_setup.gateway.results = [invalid, valid_result()]
    response = post(match_setup)
    assert response.status_code == 200
    body = response.json()
    assert body["score"] == 72
    assert len(set(body["traceIds"])) == 2
    assert body["traceId"] == body["traceIds"][-1]
    context = json.loads(match_setup.gateway.calls[1][1].content.split("\n", 1)[1])
    assert context["repair"]["reason"] == "score must equal the four breakdown dimensions"
    assert context["repair"]["previous"]["score"] == 72 + delta
    assert context["jd"] == JD
    assert context["resume"] == RESUME
    assert "exactly once" in match_setup.gateway.calls[1][1].content


SEMANTIC_ERRORS = [
    ("score", -1),
    ("score", 101),
    ("breakdown.mustHave", -1),
    ("breakdown.mustHave", 46),
    ("breakdown.responsibilities", 26),
    ("breakdown.evidenceQuality", 21),
    ("breakdown.bonus", 11),
    ("matched", ["完整短句"] * 2),
    ("matched", ["完整短句"] * 9),
    ("missing", []),
    ("missing", ["完整短句"] * 9),
    ("suggestions", ["完整短句"]),
    ("suggestions", ["完整短句"] * 7),
    ("focus", ["完整短句"]),
    ("focus", ["完整短句"] * 6),
    ("matched", ["a", "完整短句", "完整短句"]),
    ("missing", ["   "]),
    ("suggestions", ["短", "完整短句"]),
    ("focus", ["短", "完整短句"]),
    ("level", " "),
    ("summary", " "),
    ("evidence", []),
    ("evidence.0.requirement", " "),
    ("evidence.0.resumeEvidence", " "),
    ("evidence.0.verdict", "invented"),
    ("evidence.0.resumeEvidence", "PRIVATE_INVENTED_RESUME_FACT"),
]


def set_value(result, path, value):
    parts = path.split(".")
    target = result
    for key in parts[:-1]:
        target = target[int(key)] if isinstance(target, list) else target[key]
    target[parts[-1]] = value


@pytest.mark.parametrize("path,value", SEMANTIC_ERRORS)
def test_invalid_semantics_are_repaired_at_most_once(match_setup, path, value, caplog, capsys):
    invalid = valid_result()
    set_value(invalid, path, value)
    match_setup.gateway.results = [invalid, invalid, valid_result()]
    response = post(match_setup)
    assert response.status_code == 503
    assert response.json() == {"error": {"code": "matching_failed", "message": "Semantic matching is temporarily unavailable", "retryable": True}}
    assert len(match_setup.gateway.calls) == 2
    assert "PRIVATE_INVENTED_RESUME_FACT" not in response.text + caplog.text + capsys.readouterr().out


@pytest.mark.parametrize("field,value", [("score", "72"), ("score", True), ("score", 72.0), ("summary", None), ("evidence", None), ("extra", "PRIVATE_PAYLOAD")])
def test_schema_failure_never_retries_or_fabricates(match_setup, field, value):
    invalid = valid_result()
    invalid[field] = value
    match_setup.gateway.results = [invalid, valid_result()]
    response = post(match_setup)
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "matching_failed"
    assert "PRIVATE_PAYLOAD" not in response.text
    assert len(match_setup.gateway.calls) == 1


@pytest.mark.parametrize("failure", [ModelNotFoundError(), ModelOutputInvalidError(), ModelUnavailableError(), RuntimeError("PRIVATE_JD_RESUME_CREDENTIAL")])
def test_provider_failure_is_sanitized_and_not_repaired(match_setup, failure, caplog, capsys):
    match_setup.gateway.results = [failure, valid_result()]
    response = post(match_setup)
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "matching_failed"
    assert len(match_setup.gateway.calls) == 1
    assert "PRIVATE_JD_RESUME_CREDENTIAL" not in response.text + caplog.text + capsys.readouterr().out
    assert not any(record.exc_info for record in caplog.records)


@pytest.mark.parametrize(
    "body,code",
    [
        ({}, "validation_error"),
        ({"jd": "j"}, "validation_error"),
        ({"resume": "r"}, "validation_error"),
        ({"jd": " ", "resume": "r"}, "validation_error"),
        ({"jd": 1, "resume": "r"}, "invalid_json"),
        ({"jd": "j", "resume": []}, "invalid_json"),
        ({"jd": "j", "resume": "r", "model": "unknown"}, "invalid_json"),
    ],
)
def test_match_input_is_strict(match_setup, body, code):
    response = match_setup.client.post("/api/match", json=body)
    assert response.status_code == 400
    assert response.json()["error"]["code"] == code
    assert match_setup.gateway.calls == []


@pytest.mark.parametrize("body", [b"{", b"[]", b"null", b"{} {}"])
def test_malformed_json_never_calls_model(match_setup, body):
    response = match_setup.client.post("/api/match", content=body)
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_json"
    assert match_setup.gateway.calls == []


def test_match_body_limit_uses_interview_byte_limit(match_setup):
    settings = match_setup.client.app.state.settings
    assert settings.offerpilot_max_interview_bytes == 2 << 20
    settings.offerpilot_max_interview_bytes = 32
    response = match_setup.client.post("/api/match", content=json.dumps({"jd": "中" * 20, "resume": "文"}, ensure_ascii=False).encode(), headers={"content-length": "1"})
    assert response.status_code == 413
    assert response.json()["error"]["code"] == "body_too_large"
    assert match_setup.gateway.calls == []


def test_unconfigured_matcher_wins_before_body_validation(offerpilot_client):
    offerpilot_client.app.state.matcher = object()
    response = offerpilot_client.post("/api/match", content=b"{")
    assert response.status_code == 503
    assert response.json() == {"error": {"code": "matcher_unavailable", "message": "Resume matcher Agent is not configured", "retryable": True}}


def test_matcher_times_out_without_repair(match_setup):
    class BlockedGateway:
        async def generate_structured(self, *args):
            await asyncio.Event().wait()

    from app.offerpilot.job_match import MatchRequest, ResumeMatcher

    async def run():
        matcher = ResumeMatcher(BlockedGateway(), timeout=0.01)
        with pytest.raises(TimeoutError):
            await matcher.match(MatchRequest(jd=JD, resume=RESUME))

    asyncio.run(run())


def test_real_gateway_alias_failure_has_no_fallback(match_setup):
    from app.offerpilot.job_match import ResumeMatcher

    def reject_alias(alias):
        raise ValueError("PRIVATE_UNKNOWN_ALIAS")

    def forbid_factory(alias):
        pytest.fail("unknown alias must not construct a model")

    gateway = OfferPilotModelGateway(default_model="absent", factory=forbid_factory, model_config_resolver=reject_alias)
    match_setup.client.app.state.offerpilot_services = OfferPilotServices(settings=match_setup.client.app.state.settings, matcher=ResumeMatcher(gateway))
    response = post(match_setup)
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "matching_failed"
    assert "PRIVATE_UNKNOWN_ALIAS" not in response.text
    assert not gateway._models


@pytest.mark.parametrize("failure", ["parse", "provider", "factory"])
def test_real_gateway_failures_preserve_safe_http_contract(match_setup, failure, caplog, capsys):
    from app.offerpilot.job_match import ResumeMatcher

    calls = []

    class Structured:
        async def ainvoke(self, messages):
            calls.append(messages)
            if failure == "parse":
                return {"score": "PRIVATE_INVALID_RESULT"}
            raise RuntimeError("PRIVATE_PROVIDER_JD_RESUME_KEY")

    class Provider:
        def with_structured_output(self, schema):
            return Structured()

    def factory(alias):
        if failure == "factory":
            raise RuntimeError("PRIVATE_FACTORY_CONFIGURATION")
        return Provider()

    gateway = OfferPilotModelGateway(default_model="configured", factory=factory, model_config_resolver=lambda alias: SimpleNamespace(supports_vision=False))
    match_setup.client.app.state.offerpilot_services = OfferPilotServices(settings=match_setup.client.app.state.settings, matcher=ResumeMatcher(gateway))
    response = post(match_setup)
    assert response.status_code == 503
    assert response.json() == {"error": {"code": "matching_failed", "message": "Semantic matching is temporarily unavailable", "retryable": True}}
    assert len(calls) == (0 if failure == "factory" else 1)
    public = response.text + caplog.text + capsys.readouterr().out
    assert "PRIVATE_" not in public
    assert not any(record.exc_info for record in caplog.records)


@pytest.mark.parametrize("score,breakdown", [(0, {"mustHave": 0, "responsibilities": 0, "evidenceQuality": 0, "bonus": 0}), (100, {"mustHave": 45, "responsibilities": 25, "evidenceQuality": 20, "bonus": 10})])
def test_score_boundaries_are_preserved_from_model(match_setup, score, breakdown):
    result = valid_result()
    result.update(score=score, breakdown=breakdown)
    match_setup.gateway.results = [result]
    response = post(match_setup)
    assert response.status_code == 200
    assert response.json()["score"] == score
    assert response.json()["breakdown"] == breakdown


def test_grounding_allows_whitespace_normalization_and_missing_explanations(match_setup):
    result = valid_result()
    result["evidence"][0]["resumeEvidence"] = " 使用\nPython 开发服务 "
    result["evidence"][-1]["resumeEvidence"] = "简历未提供博士学历证明"
    match_setup.gateway.results = [result]
    assert post(match_setup).status_code == 200


def test_positive_evidence_grounding_repair_includes_exact_reason(match_setup):
    result = valid_result()
    result["evidence"][0]["resumeEvidence"] = "虚构生产级集群经历"
    match_setup.gateway.results = [result, valid_result()]
    assert post(match_setup).status_code == 200
    context = json.loads(match_setup.gateway.calls[1][1].content.split("\n", 1)[1])
    assert context["repair"]["reason"] == "matched and partial resumeEvidence must quote the supplied resume"


def test_matched_claims_require_positive_evidence_at_collection_level(match_setup):
    result = valid_result()
    for evidence in result["evidence"]:
        evidence["verdict"] = "missing"
    match_setup.gateway.results = [result, valid_result()]
    response = post(match_setup)
    assert response.status_code == 200
    assert len(match_setup.gateway.calls) == 2
    context = json.loads(match_setup.gateway.calls[1][1].content.split("\n", 1)[1])
    assert context["repair"]["reason"] == "matched claims require at least one matched or partial evidence mapping"


def test_go_three_matched_two_positive_evidence_contract_is_valid(match_setup):
    result = valid_result()
    result["evidence"].pop(2)
    match_setup.gateway.results = [result]
    response = post(match_setup)
    assert response.status_code == 200
    assert len(response.json()["matched"]) == 3
    assert len(response.json()["evidence"]) == 3
    assert len(match_setup.gateway.calls) == 1


def test_blank_service_input_fails_before_generation():
    from app.offerpilot.job_match import MatchRequest, ResumeMatcher

    gateway = ScriptedGateway()
    with pytest.raises(ValueError, match="jd and resume are required"):
        asyncio.run(ResumeMatcher(gateway).match(MatchRequest(jd=" ", resume=RESUME)))
    assert gateway.calls == []
