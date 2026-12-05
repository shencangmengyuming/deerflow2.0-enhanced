"""Mock LLM client for testing without DeerFlow."""

import json
from typing import Any


class MockModelClient:
    """Mock LLM client that generates reasonable fake responses."""

    async def structured_generate(
        self,
        prompt: str,
        schema: dict,
        temperature: float = 0.7,
        max_tokens: int = 2000,
    ) -> dict:
        """Generate mock structured response."""
        # Analyze prompt to understand what's being asked
        prompt_lower = prompt.lower()

        # Profile extraction
        if "提取结构化的候选人档案" in prompt or "jd" in prompt_lower:
            return self._mock_profile_response(prompt)

        # Question generation
        if "生成" in prompt and "问题" in prompt:
            return self._mock_question_response(prompt)

        # Assessment
        if "评估" in prompt or "assessment" in prompt_lower:
            return self._mock_assessment_response(prompt)

        # Default empty response
        return {}

    async def generate(
        self,
        prompt: str,
        temperature: float = 0.7,
        max_tokens: int = 1000,
    ) -> dict:
        """Generate mock text response."""
        if "总结报告" in prompt or "report" in prompt.lower():
            return {"text": "候选人展现了良好的技术能力和项目经验，建议进入下一轮面试。"}

        return {"text": "这是一个模拟的 LLM 响应。"}

    def _mock_profile_response(self, prompt: str) -> dict:
        """Mock profile extraction response."""
        # Extract some keywords from prompt
        has_distributed = "distributed" in prompt.lower() or "分布式" in prompt
        has_backend = "backend" in prompt.lower() or "后端" in prompt
        has_payment = "payment" in prompt.lower() or "支付" in prompt

        requirements = []
        if has_distributed:
            requirements.append({"id": "req_1", "label": "分布式系统经验"})
        if has_backend:
            requirements.append({"id": "req_2", "label": "后端开发能力"})

        if not requirements:
            requirements.append({"id": "req_1", "label": "技术能力"})

        projects = []
        if has_payment:
            projects.append({"id": "proj_1", "label": "支付网关项目"})
        else:
            projects.append({"id": "proj_1", "label": "核心业务系统"})

        coverage = [
            {"id": "coverage_1", "label": requirements[0]["label"], "priority": 1}
        ]

        return {
            "jd": {
                "title": "Backend Engineer" if "backend" in prompt.lower() else "Software Engineer",
                "requirements": requirements,
                "responsibilities": [],
            },
            "resume": {
                "skills": ["Go", "Python", "Redis", "PostgreSQL"],
                "projects": projects,
            },
            "coverage": coverage,
        }

    def _mock_question_response(self, prompt: str) -> dict:
        """Mock question generation response."""
        # Determine question type
        is_project = "project" in prompt.lower() or "项目" in prompt

        if "prerequisite" in prompt.lower() or "基础" in prompt:
            text = "请先解释一下分布式系统中 CAP 定理的含义和应用场景。"
            kind = "knowledge"
        elif "follow_up" in prompt.lower() or "继续" in prompt:
            if "metrics" in prompt.lower() or "指标" in prompt:
                text = "具体的性能指标是多少？系统的 QPS 和 P99 延迟分别是什么水平？"
            elif "ownership" in prompt.lower() or "职责" in prompt:
                text = "在这个项目中，哪些模块是你个人负责设计和实现的？"
            elif "tradeoff" in prompt.lower() or "权衡" in prompt:
                text = "在选择这个技术方案时，你考虑了哪些其他方案？为什么最终选择这个？"
            else:
                text = "能详细描述一下具体的实现细节和遇到的技术挑战吗？"
            kind = "project" if is_project else "knowledge"
        else:
            # Initial question
            if is_project:
                text = "请详细介绍一下你负责的核心项目，包括项目背景、技术架构和你的具体职责。"
                kind = "project"
            else:
                text = "请描述一下你对分布式系统设计的理解，包括核心原则和常见挑战。"
                kind = "knowledge"

        return {"text": text, "kind": kind}

    def _mock_assessment_response(self, prompt: str) -> dict:
        """Mock assessment response."""
        # Analyze answer length from prompt
        answer_text = ""
        if "候选人回答：" in prompt:
            answer_text = prompt.split("候选人回答：")[1].split("\n\n")[0]

        answer_length = len(answer_text)

        # Score based on length (simple heuristic)
        if answer_length < 50:
            return {
                "correctness": 2,
                "depth": 1,
                "specificity": 1,
                "ownership": 1,
                "metrics": 1,
                "tradeoffs": 1,
                "strengths": [],
                "gaps": ["回答过于简短", "缺少具体细节和案例"],
                "factual_errors": [],
            }
        elif answer_length < 150:
            return {
                "correctness": 3,
                "depth": 3,
                "specificity": 2,
                "ownership": 2,
                "metrics": 2,
                "tradeoffs": 2,
                "strengths": ["回答了基本问题", "提到了相关技术"],
                "gaps": ["需要补充量化指标", "缺少技术权衡分析"],
                "factual_errors": [],
            }
        else:
            # Check for good indicators
            has_metrics = any(
                keyword in answer_text.lower()
                for keyword in ["qps", "延迟", "latency", "throughput", "性能"]
            )
            has_ownership = any(
                keyword in answer_text.lower()
                for keyword in ["我负责", "我设计", "我实现", "我优化"]
            )
            has_tradeoffs = any(
                keyword in answer_text.lower()
                for keyword in ["权衡", "trade-off", "选择", "对比", "方案"]
            )

            return {
                "correctness": 4,
                "depth": 4,
                "specificity": 4,
                "ownership": 4 if has_ownership else 3,
                "metrics": 4 if has_metrics else 2,
                "tradeoffs": 4 if has_tradeoffs else 2,
                "strengths": [
                    "回答详细，包含具体案例",
                    "展现了技术深度和理解",
                    "提到了实际应用场景",
                ],
                "gaps": (
                    ["可以补充更多量化数据"]
                    if not has_metrics
                    else []
                ) + (
                    ["可以详细说明技术选型的权衡过程"]
                    if not has_tradeoffs
                    else []
                ),
                "factual_errors": [],
            }
