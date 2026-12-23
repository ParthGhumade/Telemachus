import os
from pathlib import Path
from typing import Dict, Tuple
from dotenv import load_dotenv
from openai import OpenAI
import warnings

# Suppress any AFC warning if google-genai is imported elsewhere (e.g. embeddings)
warnings.filterwarnings("ignore", message=".*Direct use of automatic function calling.*")

# Load environment variables deterministically
ROOT_DIR = Path(__file__).resolve().parent.parent
load_dotenv(ROOT_DIR / ".env")
load_dotenv(Path(__file__).resolve().parent / ".env")

GROQ_BASE_URL = os.getenv("GROQ_BASE_URL", "https://api.groq.com/openai/v1")
GROQ_TIMEOUT_SECONDS = float(os.getenv("GROQ_TIMEOUT_SECONDS", "30"))


def get_llm():
    """
    Initializes and returns an OpenAI-compatible client pointed at Groq API.
    Validates that a real Groq API key is present.
    """
    key = os.getenv("groq_api_key") or os.getenv("GROQ_API_KEY")
    if not key or key.startswith("PASTE_") or key.startswith("your_") or len(key.strip()) < 10:
        raise ValueError("Groq API key is not configured. Please set 'groq_api_key' in your .env file.")

    return OpenAI(
        api_key=key.strip(),
        base_url=GROQ_BASE_URL,
        timeout=GROQ_TIMEOUT_SECONDS,
        max_retries=0,  # Explicit per-model fallback/timing handled by agents
    )


def extract_openai_usage(response) -> Dict[str, int]:
    """Extracts exact input/output/reasoning/total token counts from OpenAI-compatible usage."""
    u = getattr(response, "usage", None)
    if u is None:
        return {"input_tokens": 0, "output_tokens": 0, "thinking_tokens": 0, "total_tokens": 0}
    inp = int(getattr(u, "prompt_tokens", 0) or 0)
    out = int(getattr(u, "completion_tokens", 0) or 0)
    details = getattr(u, "completion_tokens_details", None)
    think = int(getattr(details, "reasoning_tokens", 0) or 0) if details else 0
    tot = int(getattr(u, "total_tokens", 0) or (inp + out))
    return {
        "input_tokens": inp,
        "output_tokens": out,
        "thinking_tokens": think,
        "total_tokens": tot,
    }


def groq_chat(
    client: OpenAI,
    model: str,
    system_prompt: str,
    user_message: str,
    temperature: float = 0.1,
    json_mode: bool = False,
    max_tokens: int = 2048,
    timeout: float = None,
) -> Tuple[str, Dict[str, int]]:
    """Calls Groq Chat Completions API and returns (text, token_usage_dict)."""
    kwargs = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_message},
        ],
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    if json_mode:
        kwargs["response_format"] = {"type": "json_object"}
    if timeout is not None:
        kwargs["timeout"] = timeout
    response = client.chat.completions.create(**kwargs)
    text = response.choices[0].message.content or ""
    usage = extract_openai_usage(response)
    return text, usage


def groq_chat_stream(
    client: OpenAI,
    model: str,
    system_prompt: str,
    user_message: str,
    temperature: float = 0.1,
    max_tokens: int = 1024,
    timeout: float = None,
):
    """
    Streams Groq Chat Completions tokens in real time.
    Yields ("token", str) chunks followed by ("done", usage_dict).
    """
    kwargs = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_message},
        ],
        "temperature": temperature,
        "max_tokens": max_tokens,
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    if timeout is not None:
        kwargs["timeout"] = timeout
    stream = client.chat.completions.create(**kwargs)
    usage = {"input_tokens": 0, "output_tokens": 0, "thinking_tokens": 0, "total_tokens": 0}
    for chunk in stream:
        if getattr(chunk, "usage", None) is not None:
            usage = extract_openai_usage(chunk)
        choices = getattr(chunk, "choices", None) or []
        if choices:
            delta = getattr(choices[0], "delta", None)
            content = getattr(delta, "content", None) if delta else None
            if content:
                yield ("token", content)
    yield ("done", usage)


if __name__ == "__main__":
    try:
        client = get_llm()
        print(f"Initialized Groq client successfully (base_url={GROQ_BASE_URL}).")
    except Exception as e:
        print(f"Groq client note: {e}")
