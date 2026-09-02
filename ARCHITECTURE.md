# Architecture

Coordinator-led (hub-and-spoke) multi-agent research system, backed by DeepSeek.
Researchers and the Synthesizer never communicate with each other directly —
every message passes through the Coordinator.

This document gives each diagram type a distinct job: **Context** and
**Container** are for onboarding ("what is this, what does it talk to"),
**Component/Flow** and **Sequence** are for developers extending or debugging
the pipeline, **State** is for reasoning about coordinator control flow,
**Class** is for the data contracts, and **Deployment** is for running/ops.

---

## 1. System Context Diagram

Who/what the system talks to, at the highest level.

```mermaid
flowchart TD
    User([User]) -->|"question (adoption / definition / security-only)"| Sys[["Coordinator-led\nResearch System"]]
    Sys -->|"final report or direct answer"| User
    Sys <-->|"chat.completions (JSON mode / text)\nHTTPS"| DeepSeek[(DeepSeek API\ndeepseek-chat)]
```

**Source:** entire `app/` package. **External dependency:** DeepSeek Cloud API only.

---

## 2. Container Diagram

The deployable units/modules inside the system and how they depend on each other.

```mermaid
flowchart TD
    subgraph CLI["CLI Entry Point"]
        Main["app/main.py\n(argparse: --mode)"]
    end

    subgraph Core["Coordinator Core"]
        Coord["app/coordinator.py\nrouting · dispatch ·\ncoverage checks · logging"]
    end

    subgraph Domain["Domain Layer"]
        Models["app/models.py\nPydantic schemas"]
        Prompts["app/prompts.py\nagent / synthesizer / reviewer prompts"]
        Agents["app/agents.py\nrun_subagent"]
    end

    subgraph Infra["Infrastructure"]
        LLM["app/llm_client.py\nOpenAI-SDK wrapper"]
        Config["app/config.py\n.env loader"]
    end

    Main --> Coord
    Coord --> Agents
    Coord --> Models
    Coord --> Prompts
    Agents --> Prompts
    Agents --> Models
    Agents --> LLM
    Coord --> LLM
    LLM --> Config

    LLM -->|HTTPS| DeepSeekAPI[(DeepSeek Cloud API)]
    Coord -->|writes| LogFile[(delegation_log_*.json)]
```

**Handoff note:** to swap the LLM provider, only `app/llm_client.py` +
`app/config.py` change — `coordinator.py`, `agents.py`, and `prompts.py` are
provider-agnostic.

---

## 3. Component / Runtime Flow Diagram

Internal logic inside the Coordinator container — the routing, dispatch, and
dual gap-detection pipeline.

```mermaid
flowchart TD
    U([User query]) --> R["Coordinator:\nselect_agents"]

    R -->|simple / narrow\n1 agent| DA["Direct answer\nfrom single specialist"]
    R -->|broad\nmultiple agents| DISPATCH{"Coordinator dispatches tasks"}

    DISPATCH --> PR["Productivity researcher"]
    DISPATCH --> SR["Security & governance researcher"]
    DISPATCH --> FR["Finance researcher"]
    DISPATCH --> IR["Implementation researcher"]

    PR -->|"ResearchResult:\nfindings, sources,\nconfidence, open_questions"| C1["Coordinator collects results"]
    SR --> C1
    FR --> C1
    IR --> C1

    C1 --> G1{"Coverage check #1\nfind_missing_area_gaps\n(deterministic)"}
    G1 -->|agent missing/failed| RETRY["Coordinator re-delegates\nto that specialist"]
    RETRY --> C1
    G1 -->|all required areas present| SYN1["Synthesizer:\nbuilds structured draft"]

    SYN1 --> G2{"Coverage check #2\nreview_draft_for_gaps\n(LLM reviewer vs. 7-item checklist)"}
    G2 -->|weak / missing /\ncontradictory / unsupported area| FOLLOWUP["Coordinator sends targeted\nfollow-up task to owning specialist"]
    FOLLOWUP --> C1B["Coordinator appends\nnew findings"] --> SYN2["Synthesizer:\nrevises draft"]
    G2 -->|no gaps| FINAL

    SYN2 --> FINAL(["Final recommendation report"])
    DA --> FINAL2(["Final direct answer"])

    subgraph Errors["Error handling (per agent call)"]
        E1["Timeout / invalid JSON"] --> E2["Retry once with\nnarrowed prompt"]
        E2 -->|still fails| E3["Record low-confidence\nplaceholder result\n+ log gap"]
    end

    PR -.-> Errors
    SR -.-> Errors
    FR -.-> Errors
    IR -.-> Errors

    LOG[("DelegationLog\nevery coordinator<->agent\nmessage, timestamped,\nsaved to delegation_log_*.json")]
    DISPATCH -.-> LOG
    C1 -.-> LOG
    SYN1 -.-> LOG
    SYN2 -.-> LOG
    FOLLOWUP -.-> LOG
```

---

## 4. Sequence Diagram — Happy Path (broad question, one gap found post-synthesis)

Matches the actual call order in `coordinate()`: agents are invoked
**sequentially**, not in parallel.

```mermaid
sequenceDiagram
    actor User
    participant Main as main.py
    participant Coord as Coordinator
    participant PR as Productivity
    participant SR as Security
    participant FR as Finance
    participant IR as Implementation
    participant Syn as Synthesizer
    participant Rev as Reviewer

    User->>Main: python -m app.main --mode adoption
    Main->>Coord: coordinate(query)
    Coord->>Coord: select_agents(query) -> broad, 4 agents

    Coord->>PR: ResearchTask(scope=productivity)
    PR-->>Coord: ResearchResult
    Coord->>SR: ResearchTask(scope=security)
    SR-->>Coord: ResearchResult
    Coord->>FR: ResearchTask(scope=finance)
    FR-->>Coord: ResearchResult
    Coord->>IR: ResearchTask(scope=implementation)
    IR-->>Coord: ResearchResult

    Coord->>Coord: find_missing_area_gaps() -> none
    Coord->>Syn: run_synthesizer(query, results)
    Syn-->>Coord: draft report

    Coord->>Rev: review_draft_for_gaps(draft)
    Rev-->>Coord: gap list (non-empty)

    loop for each gap
        Coord->>IR: follow-up ResearchTask(extra_context)
        IR-->>Coord: ResearchResult
    end

    Coord->>Syn: run_synthesizer(query, results) [revised]
    Syn-->>Coord: revised draft
    Coord-->>Main: final_answer
    Main-->>User: print report, save delegation_log.json
```

---

## 5. Sequence Diagram — Agent Failure & Retry

```mermaid
sequenceDiagram
    participant Coord as Coordinator
    participant Agent as Specialist Agent
    participant LLM as DeepSeek API

    Coord->>Agent: run_subagent(task)
    Agent->>LLM: chat.completions.create(json_object)
    LLM-->>Agent: malformed / non-JSON response
    Agent-->>Coord: raise SubagentError
    Coord->>Coord: log("agent_error")

    Coord->>Agent: retry run_subagent(narrowed task)
    Agent->>LLM: chat.completions.create(json_object)

    alt retry succeeds
        LLM-->>Agent: valid JSON
        Agent-->>Coord: ResearchResult
        Coord->>Coord: log("agent_retry_succeeded")
    else retry fails again
        LLM-->>Agent: still invalid
        Agent-->>Coord: raise SubagentError
        Coord->>Coord: log("agent_retry_failed")
        Coord->>Coord: build placeholder ResearchResult(confidence="low", open_questions=[error])
    end
```

---

## 6. State Diagram — Coordinator Lifecycle

```mermaid
stateDiagram-v2
    [*] --> Routing
    Routing --> DirectAnswer: single agent selected
    Routing --> Dispatching: multiple agents selected

    Dispatching --> CoverageCheck1
    CoverageCheck1 --> Dispatching: missing area found (re-delegate)
    CoverageCheck1 --> Synthesizing: all required areas covered

    Synthesizing --> ReviewingDraft
    ReviewingDraft --> FollowUpDelegation: gaps found
    FollowUpDelegation --> ReSynthesizing
    ReSynthesizing --> Done
    ReviewingDraft --> Done: no gaps found

    DirectAnswer --> Done
    Done --> [*]
```

---

## 7. Data Model (Class Diagram)

The structured contracts every message must satisfy — this is what makes
coordinator behavior evaluable and prevents vague replies.

```mermaid
classDiagram
    class ResearchTask {
        +str agent
        +str question
        +str scope
        +str required_output
        +str extra_context
    }
    class ResearchResult {
        +str agent
        +list~str~ findings
        +list~str~ sources
        +Literal confidence
        +list~str~ open_questions
    }
    class RoutingDecision {
        +Literal complexity
        +list~str~ agents
        +str reason
    }
    class Gap {
        +str area
        +str reason
        +str target_agent
        +str follow_up_instruction
    }

    RoutingDecision --> ResearchTask : generates
    ResearchTask --> ResearchResult : produces
    Gap --> ResearchTask : triggers follow-up
```

**Source:** `app/models.py`.

---

## 8. Deployment Diagram

```mermaid
flowchart TD
    subgraph Dev["Developer / test machine (Windows)"]
        Venv[".venv (Python 3.13)"]
        EnvFile[".env\nDEEPSEEK_API_KEY\nDEEPSEEK_BASE_URL\nDEEPSEEK_MODEL"]
        App["app/* modules"]
        Logs[("delegation_log_*.json")]
    end

    App -->|reads at startup| EnvFile
    App -->|writes per run| Logs
    App -->|"HTTPS POST /chat/completions"| DeepSeekAPI[(DeepSeek Cloud\napi.deepseek.com)]
```

`.env` is git-ignored; only `.env.example` (no real key) is committed.

---

## Components

| Component | Responsibility | Source |
|---|---|---|
| Coordinator | Routes queries, dispatches tasks, owns all messaging, runs both coverage checks, handles retries/failures | `app/coordinator.py` |
| Productivity researcher | Developer productivity, workflow impact, pilot metrics | `app/prompts.py`, `app/agents.py` |
| Security researcher | Data/IP exposure, supply-chain risk, technical vs. policy mitigations | `app/prompts.py`, `app/agents.py` |
| Finance researcher | Licensing, implementation, training, operational cost, ROI | `app/prompts.py`, `app/agents.py` |
| Implementation researcher | Rollout design, change management, failure modes | `app/prompts.py`, `app/agents.py` |
| Synthesizer | Combines coordinator-curated findings into the structured 8-section report; never talks to researchers | `app/coordinator.py::run_synthesizer` |
| Reviewer (LLM) | Grades the synthesized draft against the coverage checklist, returns scoped follow-up instructions | `app/coordinator.py::review_draft_for_gaps` |
| DelegationLog | Records/prints/persists every message for auditability | `app/coordinator.py::DelegationLog` |

## Key invariants

- Subagents receive no conversation history — every task carries the original question, the agent's exclusive scope, and any coordinator-provided follow-up context.
- Agent scopes are non-overlapping by prompt design (each prompt explicitly excludes the other domains).
- Gap detection runs twice: once deterministically (missing/failed agents) before synthesis, once via LLM review (weak/unsupported/contradictory claims) after synthesis — with exactly one re-synthesis pass.

## Known Limitations / Potential for Improvement

- **No correctness/truth verification, only coherence and completeness checking.**
  Neither coverage check ever verifies a claim against external ground truth. Check #1
  (`find_missing_area_gaps`) only confirms `findings` is non-empty per agent. Check #2
  (`review_draft_for_gaps`) grades the synthesized draft's internal consistency and
  checklist coverage — it never fetches, cross-checks, or fact-verifies anything outside
  the draft text itself. `confidence` is self-reported by the same LLM call that produced
  the findings, with nothing independent scoring it. `sources` accepts free-text
  "reasoning basis" (`prompts.py` schema comment) rather than a verifiable citation, so
  it can't be checked either. Net effect: a confidently wrong but internally consistent
  and checklist-complete report passes every gate in this system undetected. Closing this
  gap would require real citations (URLs) plus a verification step (retrieval-backed
  fact-check or human review) — neither exists today.
- **The re-synthesis cap is hardcoded, not critic-governed.** `review_draft_for_gaps` runs
  exactly once; the revised draft is never re-reviewed. If the second draft still has gaps,
  nothing catches it — the "stop" decision is a fixed one-iteration cap in `coordinate()`,
  not a loop that continues until the critic is satisfied (see §6 State Diagram — no edge
  returns from `ReSynthesizing`/`Done` to `ReviewingDraft`).
- **`review_draft_for_gaps` fails silently.** Any exception — including a network error or
  a malformed reviewer response, not just "no gaps found" — is swallowed by a bare
  `except Exception: return []` (`coordinator.py`). A crashed reviewer is indistinguishable
  from a clean report in the log and the final output.

## What a new developer needs from each diagram

| Task | Start with |
|---|---|
| Understand what this system is / does | §1 Context, §2 Container |
| Add a 5th specialist agent | §7 Class diagram (extend `AGENT_PROMPTS`/`AGENT_SCOPES`), §3 Component diagram |
| Debug why a report came out thin | §4 Sequence (happy path) — check which coverage check should have caught it |
| Debug a crash / bad JSON from the LLM | §5 Sequence (failure & retry) |
| Reason about coordinator control flow / add a new phase | §6 State diagram |
| Change LLM provider or deploy elsewhere | §2 Container, §8 Deployment |
