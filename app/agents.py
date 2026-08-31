import json

from . import llm_client, prompts
from .models import ResearchResult, ResearchTask


class SubagentError(Exception):
    pass


def _build_user_prompt(task: ResearchTask) -> str:
    return f"""Original user query (context only — do not answer outside your assigned scope):
{task.question}

Your assigned scope:
{task.scope}

Required output:
{task.required_output}

Additional context from the coordinator (if any):
{task.extra_context or "(none)"}
"""


def run_subagent(task: ResearchTask) -> ResearchResult:
    """Invoke a single, isolated specialist. The subagent receives no
    conversation history beyond what the coordinator explicitly includes here."""
    system_prompt = prompts.AGENT_PROMPTS[task.agent]
    user_prompt = _build_user_prompt(task)
    raw = llm_client.chat_json(system_prompt, user_prompt)
    try:
        data = json.loads(raw)
        data["agent"] = task.agent
        return ResearchResult(**data)
    except Exception as e:
        raise SubagentError(f"{task.agent} returned invalid output: {e}\nRaw: {raw}") from e
