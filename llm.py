from collections.abc import Generator
import os
import re
import time

from dotenv import load_dotenv
from langchain_core.messages import AIMessage, HumanMessage
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_openai import ChatOpenAI

from prompts import (
    build_card_extractor_prompt,
    build_tutor_prompt,
    fence_untrusted,
    get_hint_rule,
    one_line,
)
from schemas import RevisionCard

load_dotenv()

DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"
DEFAULT_NVIDIA_MODEL = "nvidia/nemotron-3.5-lightning-30b-a3b"
DEFAULT_GROQ_MODEL = "openai/gpt-oss-120b"
DEFAULT_OPENROUTER_MODEL = "openrouter/free"

MAX_HISTORY_MESSAGES = 16
COOLDOWN_SECONDS = 60.0
LLM_TIMEOUT_SECONDS = 25.0
MAX_TUTOR_TOKENS = 1024
REASONING_HEADROOM = 800  # gpt-oss counts its hidden reasoning against max_tokens

_PROVIDER_COOLDOWNS: dict[str, float] = {}
_THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)


class BYOKError(RuntimeError):
    """Raised when a user-supplied personal Gemini API key fails."""


def _env(keys: tuple[str, ...], default: str = "") -> str:
    for k in keys:
        v = os.getenv(k, "").strip()
        if v:
            return v
    return default


def _is_rate_limit_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return any(tok in msg for tok in ("429", "resource_exhausted", "rate limit", "rate_limit", "quota"))


def _classify_byok_error(exc: Exception) -> str:
    msg = str(exc).lower()
    if any(tok in msg for tok in ("api_key_invalid", "invalid api key", "api key not valid", "401", "403", "permission_denied", "unauthenticated")):
        return "Your personal Gemini API key was rejected (invalid or unauthorized). Check or clear it in Settings."
    if _is_rate_limit_error(exc):
        return "Your personal Gemini API key hit its rate limit or quota. Wait a moment or clear it in Settings."
    if any(tok in msg for tok in ("timeout", "timed out", "deadline")):
        return "Request using your personal Gemini API key timed out. Please try again."
    return "Your personal Gemini API key failed to respond. Check your key in Settings or try again."


def _content_to_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(
            item if isinstance(item, str) else str(item.get("text", ""))
            for item in content
            if isinstance(item, (str, dict))
        )
    return str(content or "")


def strip_think_blocks(text: str) -> str:
    return _THINK_RE.sub("", text).strip()


class ThinkFilter:
    """Remove <think>...</think> from a stream, even when a tag is split across chunks."""

    OPEN, CLOSE = "<think>", "</think>"

    def __init__(self) -> None:
        self.buf = ""
        self.inside = False

    def feed(self, piece: str) -> str:
        self.buf += piece
        out = []
        while True:
            tag = self.CLOSE if self.inside else self.OPEN
            pos = self.buf.lower().find(tag)
            if pos == -1:
                break
            if not self.inside:
                out.append(self.buf[:pos])
            self.buf = self.buf[pos + len(tag) :]
            self.inside = not self.inside
        keep = 0
        for n in range(min(len(tag) - 1, len(self.buf)), 0, -1):
            if tag.startswith(self.buf[-n:].lower()):
                keep = n
                break
        if not self.inside:
            out.append(self.buf[: len(self.buf) - keep])
        self.buf = self.buf[len(self.buf) - keep :]
        return "".join(out)

    def flush(self) -> str:
        rest = "" if self.inside else self.buf
        self.buf = ""
        return rest


def normalize_chat_history(messages: list) -> list:
    """Trim to MAX_HISTORY_MESSAGES and prevent consecutive same-role or dangling HumanMessage 400s."""
    trimmed = list(messages)[-MAX_HISTORY_MESSAGES:]
    normalized = []
    for msg in trimmed:
        role = "human" if getattr(msg, "type", "") == "human" else "ai"
        text = _content_to_text(getattr(msg, "content", "")).strip()
        if not text:
            continue
        if normalized and normalized[-1].type == role:
            merged = f"{normalized[-1].content}\n\n{text}"
            normalized[-1] = HumanMessage(content=merged) if role == "human" else AIMessage(content=merged)
        else:
            normalized.append(HumanMessage(content=text) if role == "human" else AIMessage(content=text))

    while normalized and normalized[-1].type == "human":
        normalized.pop()
    return normalized


def _build_provider_pool(
    structured: bool = False,
    user_gemini_key: str | None = None,
    include_cooling: bool = False,
) -> list[tuple[str, object]]:
    if user_gemini_key and user_gemini_key.strip():
        model = _env(("GEMINI_MODEL",), DEFAULT_GEMINI_MODEL)
        return [(
            "user-gemini",
            ChatGoogleGenerativeAI(
                model=model,
                google_api_key=user_gemini_key.strip(),
                timeout=LLM_TIMEOUT_SECONDS,
                max_retries=1,
                max_output_tokens=MAX_TUTOR_TOKENS if not structured else 1200,
            ),
        )]

    candidates: list[tuple[str, object]] = []
    gemini_key = _env(("GOOGLE_API_KEY", "GEMINI_API_KEY"))
    if gemini_key:
        model = _env(("GEMINI_MODEL",), DEFAULT_GEMINI_MODEL)
        candidates.append((
            "gemini",
            ChatGoogleGenerativeAI(
                model=model,
                google_api_key=gemini_key,
                timeout=LLM_TIMEOUT_SECONDS,
                max_retries=1,
                max_output_tokens=MAX_TUTOR_TOKENS if not structured else 1200,
            ),
        ))

    temp = 0.1 if structured else 0.3
    max_tok = 1200 if structured else MAX_TUTOR_TOKENS

    nvidia_key = _env(("NVIDIA_API_KEY",))
    if nvidia_key:
        candidates.append((
            "nvidia-nim",
            ChatOpenAI(
                model=_env(("NVIDIA_MODEL",), DEFAULT_NVIDIA_MODEL),
                api_key=nvidia_key,
                base_url="https://integrate.api.nvidia.com/v1",
                temperature=temp,
                max_tokens=max_tok,
                extra_body={"chat_template_kwargs": {"enable_thinking": False}},
                timeout=LLM_TIMEOUT_SECONDS,
                max_retries=0,
            ),
        ))

    groq_key = _env(("GROQ_API_KEY",))
    if groq_key:
        groq_model = _env(("GROQ_MODEL",), DEFAULT_GROQ_MODEL)
        reasons = "gpt-oss" in groq_model
        candidates.append((
            "groq",
            ChatOpenAI(
                model=groq_model,
                api_key=groq_key,
                base_url="https://api.groq.com/openai/v1",
                temperature=temp,
                max_tokens=max_tok + (REASONING_HEADROOM if reasons else 0),
                reasoning_effort="low" if reasons else None,
                timeout=LLM_TIMEOUT_SECONDS,
                max_retries=0,
            ),
        ))

    openrouter_key = _env(("OPENROUTER_API_KEY",))
    if openrouter_key and not structured:
        candidates.append((
            "openrouter",
            ChatOpenAI(
                model=_env(("OPENROUTER_MODEL",), DEFAULT_OPENROUTER_MODEL),
                api_key=openrouter_key,
                base_url="https://openrouter.ai/api/v1",
                temperature=temp,
                max_tokens=max_tok,
                timeout=LLM_TIMEOUT_SECONDS,
                max_retries=0,
            ),
        ))

    if not candidates:
        raise ValueError("No LLM API keys configured. Set GOOGLE_API_KEY (or NVIDIA_API_KEY / GROQ_API_KEY).")

    if include_cooling:
        return candidates
    now = time.monotonic()
    healthy = [(n, llm) for n, llm in candidates if _PROVIDER_COOLDOWNS.get(n, 0.0) <= now]
    return healthy if healthy else candidates


def get_configured_providers() -> list[str]:
    return [name for name, _ in _build_provider_pool(structured=False, include_cooling=True)]


def stream_tutor_reply(
    problem_title: str,
    language: str,
    verdict: str,
    constraints: str,
    code_snippet: str,
    hint_level: int,
    chat_history: list,
    user_input: str,
    problem_statement: str = "",
    code_diff: str = "",
    user_gemini_key: str | None = None,
) -> Generator[str, None, None]:
    prompt = build_tutor_prompt()
    payload = {
        "problem_title": one_line(problem_title) or "Untitled Problem",
        "language": one_line(language),
        "verdict": one_line(verdict),
        "constraints": one_line(constraints) or "Not specified",
        "problem_statement": fence_untrusted(problem_statement.strip()) or "(Not provided)",
        "code_snippet": fence_untrusted(code_snippet.strip()),
        "code_diff": fence_untrusted(code_diff.strip()) or "No code edits since previous turn.",
        "hint_level": hint_level,
        "level_rule": get_hint_rule(hint_level),
        "chat_history": normalize_chat_history(chat_history),
        "user_input": user_input.strip(),
    }

    is_byok = bool(user_gemini_key and user_gemini_key.strip())
    last_error: Exception | None = None
    for name, llm in _build_provider_pool(structured=False, user_gemini_key=user_gemini_key):
        yielded_any = False
        think = ThinkFilter()
        try:
            chain = prompt | llm
            for chunk in chain.stream(payload):
                piece = think.feed(_content_to_text(chunk.content))
                if piece:
                    yielded_any = yielded_any or bool(piece.strip())
                    yield piece
            tail = think.flush()
            if tail:
                yielded_any = yielded_any or bool(tail.strip())
                yield tail
            if yielded_any:
                return
            if is_byok:
                raise BYOKError("Your personal Gemini API key returned an empty response. Please try again.")
            last_error = RuntimeError(f"Provider '{name}' returned an empty stream.")
        except BYOKError:
            raise
        except Exception as exc:
            if is_byok:
                raise BYOKError(_classify_byok_error(exc)) from exc
            last_error = exc
            if _is_rate_limit_error(exc):
                _PROVIDER_COOLDOWNS[name] = time.monotonic() + COOLDOWN_SECONDS
            if yielded_any:
                raise
            continue

    raise RuntimeError(f"All AI providers are currently busy or unavailable. Last error: {last_error}")


def _extract_json_block(raw_text: str) -> str:
    cleaned = strip_think_blocks(raw_text)
    if "```" in cleaned:
        m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, re.DOTALL)
        if m:
            return m.group(1)
    start, end = cleaned.find("{"), cleaned.rfind("}")
    return cleaned[start : end + 1] if start != -1 and end > start else cleaned


def extract_revision_card(
    problem_title: str,
    language: str,
    verdict: str,
    constraints: str,
    code_snippet: str,
    messages: list,
    problem_statement: str = "",
    user_gemini_key: str | None = None,
) -> RevisionCard:
    prompt = build_card_extractor_prompt()
    transcript = "\n".join(
        f"{'Student' if getattr(m, 'type', '') == 'human' else 'Coach'}: {_content_to_text(getattr(m, 'content', '')).strip()}"
        for m in list(messages)[-MAX_HISTORY_MESSAGES:]
    ) or "No chat transcript yet."

    payload = {
        "problem_title": one_line(problem_title) or "Untitled Problem",
        "language": one_line(language),
        "verdict": one_line(verdict),
        "constraints": one_line(constraints) or "Not specified",
        "problem_statement": fence_untrusted(problem_statement.strip()) or "Not provided",
        "code_snippet": fence_untrusted(code_snippet.strip()),
        "transcript": fence_untrusted(transcript),
    }

    is_byok = bool(user_gemini_key and user_gemini_key.strip())
    last_error: Exception | None = None
    for name, llm in _build_provider_pool(structured=True, user_gemini_key=user_gemini_key):
        try:
            if name in ("gemini", "user-gemini"):
                return (prompt | llm.with_structured_output(RevisionCard)).invoke(payload)
            raw_msg = (prompt | llm.bind(response_format={"type": "json_object"})).invoke(payload)
            return RevisionCard.model_validate_json(_extract_json_block(_content_to_text(raw_msg.content)))
        except Exception as exc:
            if is_byok:
                raise BYOKError(_classify_byok_error(exc)) from exc
            last_error = exc
            if _is_rate_limit_error(exc):
                _PROVIDER_COOLDOWNS[name] = time.monotonic() + COOLDOWN_SECONDS
            continue

    raise RuntimeError(f"Card extraction failed across all providers. Last error: {last_error}")
