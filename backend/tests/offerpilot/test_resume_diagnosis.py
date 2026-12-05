"""Go resume diagnosis contracts, with provider I/O replaced at the boundary."""

import asyncio
import importlib
import json
from types import SimpleNamespace

import pytest
from langchain_core.messages import BaseMessage

from app.offerpilot.api.dependencies import OfferPilotServices
from app.offerpilot.model_gateway import ModelNotFoundError, ModelOutputInvalidError, ModelUnavailableError, OfferPilotModelGateway, VisionNotSupportedError


def valid_result(multimodal=False, score=82):
    return {
        "overallScore": score,
        "summary": "候选人的工程证据突出，量化结果可信，但需要进一步聚焦求职主线并说明个人贡献。",
        "strengths": ["工程经历形成清晰技术主线", "性能数据提供可核验工程证据"],
        "risks": ["次要项目数量较多削弱核心经历"],
        "diagnosis": [
            {
                "section": name,
                "score": 8,
                "evidence": ["使用 Python 开发服务并完成性能评测"],
                "issues": [],
                "suggestions": ["补充本人负责边界和压测环境"],
                "rewrite": "负责 Python 服务开发与性能评测，通过已有测试数据说明实现范围和工程改进效果。",
            }
            for name in ("教育背景", "专业技能", "工作实习", "项目实践")
        ],
        "layout": {"score": 8 if multimodal else 0, "summary": "页面标题层级稳定，正文略密。" if multimodal else "未提供页面图片，本次仅诊断文字内容。", "issues": [], "suggestions": []},
        "mode": "multimodal" if multimodal else "text_only",
    }


class RecordingGateway:
    def __init__(self, results=None):
        self.results = list(results or [valid_result()])
        self.calls = []

    async def generate_structured(self, messages, schema, model_name=None):
        self.calls.append(messages)
        value = self.results.pop(0)
        if isinstance(value, Exception):
            raise value
        return schema.model_validate(value)


@pytest.fixture
def resume_setup(offerpilot_client):
    gateway = RecordingGateway()
    module = importlib.import_module("app.offerpilot.resume_diagnosis")
    service = module.ResumeDiagnostician(gateway)
    offerpilot_client.app.state.offerpilot_services = OfferPilotServices(settings=offerpilot_client.app.state.settings, resume_diagnostician=service)
    return SimpleNamespace(client=offerpilot_client, gateway=gateway, service=service)


@pytest.mark.parametrize("path", ["/api/resume/diagnose", "/api/v1/resume/diagnose"])
def test_text_only_diagnosis_returns_complete_model_result(resume_setup, path):
    setup = resume_setup
    setup.gateway.results = [valid_result(score=91)]
    response = setup.client.post(path, json={"content": "完整简历内容" * 400, "images": []})
    assert response.status_code == 200
    output = response.json()
    assert set(output) == {"overallScore", "summary", "strengths", "risks", "diagnosis", "layout", "mode", "agent", "traceId", "traceIds"}
    expected = valid_result(score=91)
    assert {key: output[key] for key in expected} == expected
    assert output["agent"] == "resume_diagnostician"
    assert output["traceIds"] == [output["traceId"]]
    assert output["traceId"]


def test_multimodal_preserves_page_order_and_grounding_prompt(resume_setup):
    setup = resume_setup
    setup.gateway.results = [valid_result(multimodal=True)]
    images = ["data:image/jpeg;base64,page1", "data:image/png;base64,page2"]
    response = setup.client.post("/api/resume/diagnose", json={"content": "  中文简历  ", "images": images})
    assert response.status_code == 200
    assert response.json()["mode"] == "multimodal"
    assert response.json()["layout"]["score"] == 8
    messages = setup.gateway.calls[0]
    assert all(isinstance(message, BaseMessage) for message in messages)
    assert "文字是经历、数字和技术事实的唯一依据" in messages[0].content
    assert "不得把整份简历当成一个段落" in messages[0].content
    blocks = messages[1].content
    context = json.loads(blocks[0]["text"].split("\n", 1)[1])
    assert context == {"content": "中文简历", "imageCount": 2}
    assert [block["image_url"] for block in blocks[1:]] == [{"url": image, "detail": "high"} for image in images]


def test_invalid_first_result_repairs_once_with_exact_reason_and_final_trace(resume_setup):
    setup = resume_setup
    invalid = valid_result()
    invalid["diagnosis"][1]["section"] = "教育背景"
    setup.gateway.results = [invalid, valid_result()]
    response = setup.client.post("/api/resume/diagnose", json={"content": "resume"})
    assert response.status_code == 200
    result = response.json()
    assert result["overallScore"] == 82
    assert len(set(result["traceIds"])) == 2
    assert result["traceId"] == result["traceIds"][-1]
    repair = json.loads(setup.gateway.calls[1][1].content.split("\n", 1)[1])["repair"]
    assert repair["reason"] == 'duplicate section "教育背景"'
    assert repair["previous"]["diagnosis"] == invalid["diagnosis"]
    assert "exactly once" in setup.gateway.calls[1][1].content


@pytest.mark.parametrize("results", [[valid_result(), valid_result()], [valid_result(), RuntimeError("PRIVATE_RESUME_PROVIDER_CREDENTIAL")]])
def test_second_invalid_or_provider_failure_is_safe_and_never_returns_fixed_output(resume_setup, results, caplog, capsys):
    setup = resume_setup
    results[0]["summary"] = "短"
    if isinstance(results[1], dict):
        results[1]["summary"] = "短"
    setup.gateway.results = results
    response = setup.client.post("/api/resume/diagnose", json={"content": "PRIVATE_RESUME_PROVIDER_CREDENTIAL"})
    assert response.status_code == 503
    assert response.json() == {"error": {"code": "resume_diagnosis_failed", "message": "Multimodal resume diagnosis is temporarily unavailable", "retryable": True}}
    assert len(setup.gateway.calls) == 2
    assert "PRIVATE_RESUME_PROVIDER_CREDENTIAL" not in response.text + caplog.text + capsys.readouterr().out
    assert all(record.exc_info is None for record in caplog.records)


@pytest.mark.parametrize("error", [ModelNotFoundError(), ModelUnavailableError(), ModelOutputInvalidError(), VisionNotSupportedError(), RuntimeError("PRIVATE_PROVIDER")])
def test_first_model_failure_has_go_status_code_and_safe_message(resume_setup, error, caplog):
    setup = resume_setup
    setup.gateway.results = [error]
    response = setup.client.post("/api/resume/diagnose", json={"content": "PRIVATE_RESUME"})
    assert response.status_code == 503
    assert response.json() == {"error": {"code": "resume_diagnosis_failed", "message": "Multimodal resume diagnosis is temporarily unavailable", "retryable": True}}
    assert len(setup.gateway.calls) == 1
    assert "PRIVATE_" not in response.text + caplog.text


def test_missing_service_wins_before_body_validation_and_ignores_mirrors(offerpilot_client):
    offerpilot_client.app.state.resume_diagnostician = object()
    response = offerpilot_client.post("/api/resume/diagnose", content=b"{")
    assert response.status_code == 503
    assert response.json() == {"error": {"code": "resume_diagnostician_unavailable", "message": "Resume diagnostician Agent is not configured", "retryable": True}}


@pytest.mark.parametrize(
    "body,code,message,field",
    [
        ({}, "validation_error", "resume content is required", "content"),
        ({"content": " \n "}, "validation_error", "resume content is required", "content"),
        ({"content": "resume", "images": ["data:image/png;base64,x"] * 4}, "too_many_images", "at most three resume page images are allowed", "images"),
        *[
            ({"content": "resume", "images": [image]}, "invalid_image", "resume images must be bounded JPEG or PNG data URLs", "images")
            for image in ("https://example.com/image.jpg", "data:image/gif;base64,x", "DATA:image/png;base64,x", "data:image/png;base64," + "x" * (3 << 20))
        ],
    ],
)
def test_input_validation_matches_go(resume_setup, body, code, message, field):
    response = resume_setup.client.post("/api/resume/diagnose", json=body)
    assert response.status_code == 400
    assert response.json() == {"error": {"code": code, "message": message, "retryable": False, "field": field}}
    assert resume_setup.gateway.calls == []


@pytest.mark.parametrize("body", [{"resume": "legacy unsupported"}, {"content": 123}, {"content": "x", "images": "x"}, {"content": "x", "images": [123]}, {"content": "x", "extra": True}, {"content": None}])
def test_request_rejects_unknown_fields_and_wrong_types(resume_setup, body):
    response = resume_setup.client.post("/api/resume/diagnose", json=body)
    assert response.status_code == 400
    assert response.json() == {"error": {"code": "invalid_json", "message": "Invalid JSON", "retryable": False}}
    assert not resume_setup.gateway.calls


def test_body_limit_defaults_to_go_12_mib_and_counts_actual_bytes(resume_setup):
    setup = resume_setup
    settings = setup.client.app.state.offerpilot_services.settings
    assert settings.offerpilot_max_resume_diagnosis_bytes == 12 << 20
    settings.offerpilot_max_resume_diagnosis_bytes = 32
    setup.gateway.results = [valid_result()]
    accepted = b'{"content":"012345678901234567"}'
    assert len(accepted) == 32
    assert setup.client.post("/api/resume/diagnose", content=accepted).status_code == 200
    for headers in ({}, {"content-length": "1"}):
        response = setup.client.post("/api/resume/diagnose", content=accepted + b" ", headers=headers)
        assert response.status_code == 413
        assert response.json() == {"error": {"code": "body_too_large", "message": "request body exceeds 32 bytes", "retryable": False}}
    assert len(setup.gateway.calls) == 1


def test_exact_image_byte_boundary_and_three_pages_are_accepted(resume_setup):
    setup = resume_setup
    setup.gateway.results = [valid_result(multimodal=True)]
    prefix = "data:image/png;base64,"
    images = [prefix + "x" * ((3 << 20) - len(prefix)), prefix, "data:image/jpeg;base64,x"]
    assert setup.client.post("/api/resume/diagnose", json={"content": "resume", "images": images}).status_code == 200


@pytest.mark.parametrize(
    "change,reason",
    [
        (lambda r: r.update(overallScore=-1), "overallScore must be between 0 and 100"),
        (lambda r: r.update(overallScore=101), "overallScore must be between 0 and 100"),
        (lambda r: r.update(diagnosis=r["diagnosis"][:1]), "diagnosis must contain 2-9 semantic sections"),
        (lambda r: r.update(diagnosis=r["diagnosis"] * 3), "diagnosis must contain 2-9 semantic sections"),
        (lambda r: r.update(strengths=["完整中文短句"]), "strengths must contain 2-6 items"),
        (lambda r: r.update(strengths=["完整中文短句"] * 7), "strengths must contain 2-6 items"),
        (lambda r: r.update(strengths=["片段", "完整中文短句"]), "strengths contains a fragment"),
        (lambda r: r.update(risks=[]), "risks must contain 1-6 items"),
        (lambda r: r.update(risks=["完整中文短句"] * 7), "risks must contain 1-6 items"),
        (lambda r: r.update(summary="中" * 19), "summary is too short"),
        (lambda r: r["diagnosis"][0].update(section=" "), "section name is missing"),
        (lambda r: r["diagnosis"][1].update(section=" 教育背景 "), 'duplicate section "教育背景"'),
        (lambda r: r["diagnosis"][0].update(score=0), 'section "教育背景" score must be between 1 and 10'),
        (lambda r: r["diagnosis"][0].update(score=11), 'section "教育背景" score must be between 1 and 10'),
        (lambda r: r["diagnosis"][0].update(evidence=[]), "section evidence must contain 1-4 items"),
        (lambda r: r["diagnosis"][0].update(evidence=["证据"]), "section evidence contains a fragment"),
        (lambda r: r["diagnosis"][0].update(issues=[""] * 5), "section issues must contain at most four items"),
        (lambda r: r["diagnosis"][0].update(suggestions=[]), "section suggestions must contain 1-4 items"),
        (lambda r: r["diagnosis"][0].update(rewrite="中" * 19), 'section "教育背景" rewrite is too short'),
        (lambda r: r.update(mode="multimodal"), "text-only diagnosis must report mode=text_only and layout.score=0"),
        (lambda r: r["layout"].update(score=1), "text-only diagnosis must report mode=text_only and layout.score=0"),
        (lambda r: r["layout"].update(summary=" "), "layout summary is required"),
    ],
)
def test_go_domain_rules_produce_deterministic_repair_reasons(resume_setup, change, reason):
    setup = resume_setup
    invalid = valid_result()
    change(invalid)
    setup.gateway.results = [invalid, valid_result()]
    response = setup.client.post("/api/resume/diagnose", json={"content": "resume"})
    assert response.status_code == 200
    assert len(setup.gateway.calls) == 2
    repair = json.loads(setup.gateway.calls[1][1].content.split("\n", 1)[1])["repair"]
    assert repair["reason"] == reason


@pytest.mark.parametrize("length,repairs", [(1499, 0), (1500, 1)])
def test_long_resume_threshold_counts_unicode_characters(resume_setup, length, repairs):
    setup = resume_setup
    first = valid_result()
    first["diagnosis"] = first["diagnosis"][:2]
    setup.gateway.results = [first, valid_result()]
    response = setup.client.post("/api/resume/diagnose", json={"content": "中" * length})
    assert response.status_code == 200
    assert len(setup.gateway.calls) == 1 + repairs
    if repairs:
        assert '"reason":"diagnosis must contain 4-9 semantic sections"' in setup.gateway.calls[1][1].content


@pytest.mark.parametrize("score", [0, 11])
def test_multimodal_layout_requires_1_to_10(resume_setup, score):
    setup = resume_setup
    invalid = valid_result(multimodal=True)
    invalid["layout"]["score"] = score
    setup.gateway.results = [invalid, valid_result(multimodal=True)]
    response = setup.client.post("/api/resume/diagnose", json={"content": "resume", "images": ["data:image/png;base64,x"]})
    assert response.status_code == 200
    repair = json.loads(setup.gateway.calls[1][1].content[0]["text"].split("\n", 1)[1])["repair"]
    assert repair["reason"] == "multimodal diagnosis requires a 1-10 layout score"


def test_real_gateway_reuses_alias_and_rejects_unconfigured_vision_without_invocation(offerpilot_client, monkeypatch):
    module = importlib.import_module("app.offerpilot.resume_diagnosis")
    gateway_module = importlib.import_module("app.offerpilot.model_gateway.gateway")
    monkeypatch.setattr(gateway_module, "get_tracing_config", lambda: SimpleNamespace(enabled=False))
    constructed = []
    state = SimpleNamespace(calls=0)

    class Provider:
        def with_structured_output(self, schema):
            class Structured:
                async def ainvoke(self, messages):
                    state.calls += 1
                    return valid_result()

            return Structured()

    def factory(alias):
        constructed.append(alias)
        return Provider()

    gateway = OfferPilotModelGateway(factory=factory, model_config_resolver=lambda alias: SimpleNamespace(supports_vision=False), default_model="configured-alias", max_concurrent=1)
    offerpilot_client.app.state.offerpilot_services = OfferPilotServices(settings=offerpilot_client.app.state.settings, model_gateway=gateway, resume_diagnostician=module.ResumeDiagnostician(gateway))
    for _ in range(2):
        assert offerpilot_client.post("/api/resume/diagnose", json={"content": "resume"}).status_code == 200
    response = offerpilot_client.post("/api/resume/diagnose", json={"content": "resume", "images": ["data:image/png;base64,x"]})
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "resume_diagnosis_failed"
    assert constructed == ["configured-alias"]
    assert state.calls == 2


def test_diagnosis_cancellation_propagates():
    module = importlib.import_module("app.offerpilot.resume_diagnosis")

    class CancelledGateway:
        async def generate_structured(self, *args, **kwargs):
            raise asyncio.CancelledError()

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(module.ResumeDiagnostician(CancelledGateway()).diagnose(module.ResumeDiagnosisRequest(content="resume")))


def test_model_cannot_supply_agent_or_trace_identity_and_requests_are_distinct(resume_setup):
    setup = resume_setup
    forged = valid_result()
    forged.update(agent="forged-agent", traceId="forged-trace", traceIds=["forged-trace"])
    setup.gateway.results = [forged, valid_result()]
    outputs = [setup.client.post("/api/resume/diagnose", json={"content": "resume"}).json() for _ in range(2)]
    assert all(result["agent"] == "resume_diagnostician" for result in outputs)
    assert outputs[0]["traceIds"] != outputs[1]["traceIds"]
    assert all(result["traceId"] != "forged-trace" and result["traceIds"] == [result["traceId"]] for result in outputs)


@pytest.mark.parametrize("broken", [None, {}, {"overallScore": "PRIVATE_RESUME"}, {**valid_result(), "diagnosis": [{"section": "PRIVATE_RESUME"}]}])
def test_real_gateway_schema_parse_failures_fail_closed_without_repair(resume_setup, monkeypatch, broken, caplog, capsys):
    gateway_module = importlib.import_module("app.offerpilot.model_gateway.gateway")
    module = importlib.import_module("app.offerpilot.resume_diagnosis")
    monkeypatch.setattr(gateway_module, "get_tracing_config", lambda: SimpleNamespace(enabled=False))
    calls = []

    class Provider:
        def with_structured_output(self, schema):
            class Structured:
                async def ainvoke(self, messages):
                    calls.append(messages)
                    return broken

            return Structured()

    gateway = OfferPilotModelGateway(factory=lambda alias: Provider(), model_config_resolver=lambda alias: SimpleNamespace(supports_vision=False), default_model="alias", max_concurrent=1)
    resume_setup.client.app.state.offerpilot_services = OfferPilotServices(settings=resume_setup.client.app.state.settings, resume_diagnostician=module.ResumeDiagnostician(gateway))
    response = resume_setup.client.post("/api/resume/diagnose", json={"content": "PRIVATE_RESUME"})
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "resume_diagnosis_failed"
    assert len(calls) == 1
    assert "PRIVATE_RESUME" not in response.text + caplog.text + capsys.readouterr().out


def test_diagnosis_timeout_cleans_cancelled_operation(resume_setup):
    module = importlib.import_module("app.offerpilot.resume_diagnosis")
    closed = []

    class BlockedGateway:
        async def generate_structured(self, *args, **kwargs):
            try:
                await asyncio.Event().wait()
            finally:
                closed.append(True)

    resume_setup.client.app.state.offerpilot_services = OfferPilotServices(settings=resume_setup.client.app.state.settings, resume_diagnostician=module.ResumeDiagnostician(BlockedGateway(), timeout=0.01))
    response = resume_setup.client.post("/api/resume/diagnose", json={"content": "resume"})
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "resume_diagnosis_failed"
    assert closed == [True]


@pytest.mark.parametrize("body", [b"{", b"", b"{} {}", b"\xff", b"[]"])
def test_malformed_json_is_rejected_before_model_operation(resume_setup, body):
    response = resume_setup.client.post("/api/resume/diagnose", content=body)
    assert response.status_code == 400
    assert response.json() == {"error": {"code": "invalid_json", "message": "Invalid JSON", "retryable": False}}
    assert not resume_setup.gateway.calls
