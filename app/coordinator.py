import json
from datetime import datetime, timezone
from pathlib import Path

from . import llm_client, prompts
from .agents import SubagentError, run_subagent
from .models import Gap, ResearchResult, ResearchTask, RoutingDecision

# Coverage checklist (spec section: "Maintain a coverage checklist")
REQUIRED_AREAS = {
    "productivity": "Productivity evidence",
    "security": "Code quality and security",
    "finance": "Financial impact",
    "implementation": "Rollout approach",
}

AGENT_SCOPES = {
    "productivity": (
        "Assess developer productivity and workflow impact of adopting AI coding "
        "assistants over the next 12 months, including evidence quality/limitations "
        "and suitable pilot metrics."
    ),
    "security": (
        "Assess code/data security, IP exposure, supply-chain risk, and governance "
        "controls for adopting AI coding assistants."
    ),
    "finance": (
        "Estimate licensing, implementation, training, and operational costs and "
        "expected value of adopting AI coding assistants over 12 months."
    ),
    "implementation": (
        "Design a rollout approach (pilot structure, change management, metrics, "
        "failure modes) for adopting AI coding assistants."
    ),
}

REQUIRED_OUTPUT = (
    "Findings, sources/evidence basis, confidence level, and open questions "
    "relevant to your scope only."
)


class DelegationLog:
    """Every coordinator<->agent message passes through here — the single hub."""

    def __init__(self):
        self.events = []

    def log(self, event_type: str, **data):
        entry = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "event": event_type,
            **data,
        }
        self.events.append(entry)
        print(f"[{entry['timestamp']}] {event_type}: {data}")

    def save(self, path: str):
        Path(path).write_text(json.dumps(self.events, indent=2), encoding="utf-8")


def select_agents(query: str) -> RoutingDecision:
    """Dynamic routing: analyze the query before delegation instead of always
    running the full pipeline."""
    q = query.lower()

    if "what is" in q and "coding assistant" in q:
        return RoutingDecision(
            complexity="simple",
            agents=["productivity"],
            reason=(
                "Definitional question with no adoption decision, cost, or "
                "security dimension — routed to a single specialist instead of "
                "the full pipeline."
            ),
        )

    security_terms = ["security", "privacy", "governance", "ip", "compliance"]
    other_terms = ["productivity", "cost", "budget", "rollout", "adopt", "workflow", "pilot"]
    if any(w in q for w in security_terms) and not any(w in q for w in other_terms):
        return RoutingDecision(
            complexity="narrow",
            agents=["security"],
            reason=(
                "Question is scoped to security/governance only — productivity, "
                "finance, and rollout are not implicated, so only the security "
                "specialist is invoked."
            ),
        )

    selected = []
    if any(w in q for w in ["productivity", "adopt", "workflow", "engineering"]):
        selected.append("productivity")
    if any(w in q for w in ["security", "privacy", "governance", "ip", "compliance", "adopt"]):
        selected.append("security")
    if any(w in q for w in ["cost", "budget", "license", "roi", "adopt"]):
        selected.append("finance")
    if any(w in q for w in ["rollout", "pilot", "implementation", "adopt"]):
        selected.append("implementation")

    if not selected:
        selected = list(REQUIRED_AREAS.keys())

    broad = len(selected) > 1
    return RoutingDecision(
        complexity="broad" if broad else "narrow",
        agents=selected,
        reason=(
            "Adoption-decision question requires cross-cutting analysis "
            "(productivity, security, cost, rollout), so every implicated "
            "specialist is invoked with a distinct, non-overlapping scope."
            if broad
            else "Only one specialist domain is implicated by this question."
        ),
    )


def create_task(agent: str, query: str, extra_context: str = "") -> ResearchTask:
    return ResearchTask(
        agent=agent,
        question=query,
        scope=AGENT_SCOPES[agent],
        required_output=REQUIRED_OUTPUT,
        extra_context=extra_context,
    )


def run_subagent_with_recovery(task: ResearchTask, log: DelegationLog) -> ResearchResult:
    """The coordinator owns failure handling: retry once with a narrowed prompt,
    otherwise proceed while clearly marking the gap."""
    log.log(
        "coordinator_to_agent",
        agent=task.agent,
        scope=task.scope,
        extra_context=task.extra_context or None,
    )
    try:
        result = run_subagent(task)
    except SubagentError as e:
        log.log("agent_error", agent=task.agent, error=str(e))
        narrowed = ResearchTask(
            agent=task.agent,
            question=task.question,
            scope=task.scope,
            required_output=task.required_output + " Keep the response concise and strictly valid JSON.",
            extra_context=task.extra_context,
        )
        try:
            result = run_subagent(narrowed)
            log.log("agent_retry_succeeded", agent=task.agent)
        except SubagentError as e2:
            log.log("agent_retry_failed", agent=task.agent, error=str(e2))
            result = ResearchResult(
                agent=task.agent,
                findings=[],
                sources=[],
                confidence="low",
                open_questions=[f"{task.agent} research failed after retry: {e2}"],
            )

    log.log(
        "agent_to_coordinator",
        agent=result.agent,
        confidence=result.confidence,
        findings_count=len(result.findings),
        open_questions=result.open_questions,
    )
    return result


def find_missing_area_gaps(selected_agents: list[str], results: list[ResearchResult]) -> list[Gap]:
    """Deterministic half of gap detection: an agent was selected but produced
    nothing usable (e.g. it failed, or was never invoked)."""
    succeeded = {r.agent for r in results if r.findings}
    gaps = []
    for agent, area in REQUIRED_AREAS.items():
        if agent in selected_agents and agent not in succeeded:
            gaps.append(
                Gap(
                    area=area,
                    reason=f"{agent} was selected but returned no usable findings.",
                    target_agent=agent,
                    follow_up_instruction=f"Retry {agent} research with a narrower, more specific scope.",
                )
            )
    return gaps


def review_draft_for_gaps(draft: str) -> list[Gap]:
    """LLM half of gap detection: ask a reviewer to check the synthesized draft
    against the full coverage checklist, catching gaps the deterministic check
    can't see (weak, contradictory, or unsupported claims)."""
    raw = llm_client.chat_json(prompts.REVIEWER_PROMPT, f"Draft report:\n\n{draft}")
    try:
        data = json.loads(raw)
        return [Gap(**g) for g in data.get("gaps", [])]
    except Exception:
        return []


def run_synthesizer(query: str, results: list[ResearchResult], log: DelegationLog) -> str:
    """The synthesizer only ever sees coordinator-curated findings, never talks
    to researchers directly."""
    findings_payload = json.dumps([r.model_dump() for r in results], indent=2)
    user_prompt = f"User question:\n{query}\n\nCoordinator-curated findings:\n{findings_payload}"
    log.log("coordinator_to_synthesizer", num_findings=len(results))
    draft = llm_client.chat_text(prompts.SYNTHESIZER_PROMPT, user_prompt)
    log.log("synthesizer_to_coordinator", length=len(draft))
    return draft


def _direct_answer(result: ResearchResult) -> str:
    findings = "\n".join(f"- {f}" for f in result.findings)
    return f"Answering directly from the {result.agent} specialist (confidence: {result.confidence}):\n\n{findings}"


def coordinate(query: str, omit_agents: list[str] | None = None, log_path: str | None = None) -> dict:
    """The single communication hub. Researchers and the synthesizer never
    talk to each other directly — every message is created, sent, and
    received here."""
    log = DelegationLog()
    omit_agents = omit_agents or []

    routing = select_agents(query)
    log.log("routing_decision", complexity=routing.complexity, agents=routing.agents, reason=routing.reason)

    active_agents = [a for a in routing.agents if a not in omit_agents]
    if omit_agents:
        log.log("agents_intentionally_omitted", omitted=omit_agents)

    results: list[ResearchResult] = []
    for agent in active_agents:
        task = create_task(agent, query)
        results.append(run_subagent_with_recovery(task, log))

    # Coverage check #1: was every selected area actually covered?
    missing_gaps = find_missing_area_gaps(routing.agents, results)
    for gap in missing_gaps:
        log.log("gap_detected", source="coverage_check", area=gap.area, target_agent=gap.target_agent)
        task = create_task(gap.target_agent, query, extra_context=gap.follow_up_instruction)
        results.append(run_subagent_with_recovery(task, log))

    if len(routing.agents) == 1:
        final_answer = _direct_answer(results[0])
        log.log("direct_answer", agent=results[0].agent)
        if log_path:
            log.save(log_path)
        return {
            "routing": routing.model_dump(),
            "results": [r.model_dump() for r in results],
            "final_answer": final_answer,
            "log": log.events,
        }

    draft = run_synthesizer(query, results, log)

    # Coverage check #2: does the synthesized draft still have weak/missing/
    # contradictory/unsupported areas? Re-delegate and re-synthesize once.
    review_gaps = review_draft_for_gaps(draft)
    if review_gaps:
        for gap in review_gaps:
            log.log(
                "gap_detected",
                source="synthesis_review",
                area=gap.area,
                target_agent=gap.target_agent,
                reason=gap.reason,
            )
            task = create_task(gap.target_agent, query, extra_context=gap.follow_up_instruction)
            results.append(run_subagent_with_recovery(task, log))
        draft = run_synthesizer(query, results, log)
        log.log("synthesizer_revised")

    if log_path:
        log.save(log_path)

    return {
        "routing": routing.model_dump(),
        "results": [r.model_dump() for r in results],
        "final_answer": draft,
        "log": log.events,
    }
