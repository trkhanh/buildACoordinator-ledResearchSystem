from typing import Literal

from pydantic import BaseModel


class ResearchResult(BaseModel):
    agent: str
    findings: list[str]
    sources: list[str]
    confidence: Literal["low", "medium", "high"]
    open_questions: list[str]


class ResearchTask(BaseModel):
    agent: str
    question: str
    scope: str
    required_output: str
    extra_context: str = ""


class RoutingDecision(BaseModel):
    complexity: Literal["simple", "narrow", "broad"]
    agents: list[str]
    reason: str


class Gap(BaseModel):
    area: str
    reason: str
    target_agent: str
    follow_up_instruction: str
