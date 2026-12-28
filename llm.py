from collections.abc import Generator
import os
from dotenv import load_dotenv
from langchain_google_genai import ChatGoogleGenerativeAI
from prompts import build_card_extractor_prompt, build_tutor_prompt, get_hint_rule
from schemas import RevisionCard

load_dotenv()

DEFAULT_MODEL = "gemini-3.5-flash-lite"


def _resolve_secret(keys: tuple[str, ...], default: str = "") -> str:
    for key in keys:
        val = os.getenv(key, "").strip()
        if val:
            return val
    try:
        import streamlit as st
        for key in keys:
            val = str(st.secrets.get(key, "")).strip()
            if val:
                return val
    except Exception:
        pass
    return default


def get_llm(temperature: float = 0.2) -> ChatGoogleGenerativeAI:
    api_key = _resolve_secret(("GOOGLE_API_KEY", "GEMINI_API_KEY"))
    if not api_key:
        raise ValueError(
            "Missing Gemini API key. Set GOOGLE_API_KEY or GEMINI_API_KEY in .env or Streamlit secrets."
        )

    model_name = _resolve_secret(("GEMINI_MODEL",), default=DEFAULT_MODEL)
    return ChatGoogleGenerativeAI(
        model=model_name,
        google_api_key=api_key,
        temperature=temperature,
    )


def _content_to_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict) and "text" in item:
                parts.append(str(item["text"]))
        return "".join(parts)
    return str(content or "")


def stream_tutor_reply(
    problem_title: str,
    language: str,
    verdict: str,
    constraints: str,
    code_snippet: str,
    hint_level: int,
    chat_history: list,
    user_input: str,
) -> Generator[str, None, None]:
    prompt = build_tutor_prompt()
    llm = get_llm(temperature=0.3)
    chain = prompt | llm

    payload = {
        "problem_title": problem_title.strip() or "Untitled Problem",
        "language": language,
        "verdict": verdict,
        "constraints": constraints.strip() or "Not specified",
        "code_snippet": code_snippet.strip(),
        "hint_level": hint_level,
        "level_rule": get_hint_rule(hint_level),
        "chat_history": chat_history,
        "user_input": user_input.strip(),
    }

    for chunk in chain.stream(payload):
        text = _content_to_text(chunk.content)
        if text:
            yield text


def get_tutor_reply(
    problem_title: str,
    language: str,
    verdict: str,
    constraints: str,
    code_snippet: str,
    hint_level: int,
    chat_history: list,
    user_input: str,
) -> str:
    return "".join(
        stream_tutor_reply(
            problem_title=problem_title,
            language=language,
            verdict=verdict,
            constraints=constraints,
            code_snippet=code_snippet,
            hint_level=hint_level,
            chat_history=chat_history,
            user_input=user_input,
        )
    )


def _format_transcript(messages: list) -> str:
    if not messages:
        return "No chat transcript yet; infer the bug and fix directly from the code and verdict."

    lines = []
    for msg in messages:
        role = "Student" if getattr(msg, "type", "") == "human" else "Coach"
        text = _content_to_text(getattr(msg, "content", "")).strip()
        if text:
            lines.append(f"{role}: {text}")
    return "\n".join(lines)


def extract_revision_card(
    problem_title: str,
    language: str,
    verdict: str,
    constraints: str,
    code_snippet: str,
    messages: list,
) -> RevisionCard:
    prompt = build_card_extractor_prompt()
    structured_llm = get_llm(temperature=0.0).with_structured_output(RevisionCard)
    chain = prompt | structured_llm

    payload = {
        "problem_title": problem_title.strip() or "Untitled Problem",
        "language": language,
        "verdict": verdict,
        "constraints": constraints.strip() or "Not specified",
        "code_snippet": code_snippet.strip(),
        "transcript": _format_transcript(messages),
    }

    return chain.invoke(payload)