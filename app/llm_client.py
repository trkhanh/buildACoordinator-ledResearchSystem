from openai import OpenAI

from . import config

_client = OpenAI(api_key=config.DEEPSEEK_API_KEY, base_url=config.DEEPSEEK_BASE_URL)


def chat_json(system_prompt: str, user_prompt: str, model: str | None = None) -> str:
    response = _client.chat.completions.create(
        model=model or config.DEEPSEEK_MODEL,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        response_format={"type": "json_object"},
        temperature=0.3,
    )
    return response.choices[0].message.content


def chat_text(system_prompt: str, user_prompt: str, model: str | None = None) -> str:
    response = _client.chat.completions.create(
        model=model or config.DEEPSEEK_MODEL,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        temperature=0.4,
    )
    return response.choices[0].message.content
