"""A bounded Gemini SDK call with sanitized, typed outcomes."""

from datetime import UTC, datetime
from email.utils import parsedate_to_datetime

import httpx2 as httpx
from google import genai
from google.genai import errors, types
from pydantic import ValidationError

from services.schemas import MODEL, StructuredReply
from services.usage import usage_for

MESSAGES = {
    "disabled": ("Generation is currently disabled. You can still manage local chats.", 503),
    "missing_key": ("Generation is unavailable. The server has no Gemini API key.", 503),
    "provider_auth": ("Gemini rejected the server credential. Check the API key and project access.", 503),
    "model_unavailable": ("The configured Gemini model is unavailable to this project.", 503),
    "provider_quota": ("Gemini quota or rate limits were reached. Try again later.", 429),
    "provider_timeout": ("Gemini took too long. Retry when ready.", 504),
    "provider_network": ("The server could not reach Gemini. Try again shortly.", 502),
    "provider_error": ("Gemini could not complete the request. Try again shortly.", 502),
    "blocked": ("Gemini blocked the response. Try rephrasing your message.", 422),
    "truncated": ("Gemini reached the output limit. Increase it or ask for a shorter answer.", 422),
    "empty": ("Gemini returned no complete answer. Try rephrasing your message.", 502),
    "invalid_json": ("Gemini returned incomplete or invalid structured data. Try again or use Text mode.", 502),
}


class GenerationError(Exception):
    def __init__(self, code, *, usage=None, retry_after=None):
        super().__init__(code)
        self.code = code
        self.usage = usage
        self.retry_after = retry_after


def retry_seconds(error):
    value = getattr(getattr(error, "response", None), "headers", {}).get("Retry-After", "")
    if value.isascii() and value.isdigit() and len(value) < 10:
        return int(value)
    try:
        retry_at = parsedate_to_datetime(value)
        if retry_at.tzinfo is None:
            return None
        return max(0, int((retry_at - datetime.now(UTC)).total_seconds()))
    except (TypeError, ValueError, OverflowError):
        return None


def contents_for(history, prompt):
    contents = []
    for exchange in history:
        contents.extend([
            types.Content(role="user", parts=[types.Part(text=exchange.user)]),
            types.Content(role="model", parts=[types.Part(text=exchange.assistant)]),
        ])
    contents.append(types.Content(role="user", parts=[types.Part(text=prompt)]))
    return contents


def generate(api_key, data, history):
    config = types.GenerateContentConfig(
        system_instruction=data.instructions or None,
        max_output_tokens=data.max_output_tokens,
        thinking_config=types.ThinkingConfig(
            thinking_level=data.thinking.upper(), include_thoughts=False
        ),
    )
    if data.mode == "json":
        config.response_mime_type = "application/json"
        config.response_json_schema = StructuredReply.model_json_schema()

    try:
        with genai.Client(
            api_key=api_key,
            vertexai=False,
            http_options=types.HttpOptions(
                api_version="v1beta", timeout=20_000,
                retry_options=types.HttpRetryOptions(attempts=1),
            ),
        ) as client:
            result = client.models.generate_content(
                model=MODEL, contents=contents_for(history, data.prompt), config=config,
            )
    except httpx.TimeoutException:
        raise GenerationError("provider_timeout") from None
    except httpx.RequestError:
        raise GenerationError("provider_network") from None
    except errors.APIError as error:
        code = error.code
        details = str(error.details)
        auth_error = code in (401, 403) or (code == 400 and "API_KEY_INVALID" in details)
        if auth_error:
            raise GenerationError("provider_auth", retry_after=retry_seconds(error)) from None
        mapping = {404: "model_unavailable", 408: "provider_timeout", 504: "provider_timeout", 429: "provider_quota"}
        raise GenerationError(
            mapping.get(code, "provider_error"), retry_after=retry_seconds(error),
        ) from None

    actual_model = result.model_version or MODEL
    usage = usage_for(actual_model, result.usage_metadata)
    feedback = result.prompt_feedback
    if feedback and feedback.block_reason not in (None, "BLOCKED_REASON_UNSPECIFIED"):
        raise GenerationError("blocked", usage=usage)
    candidate = (result.candidates or [None])[0]
    finish = candidate.finish_reason if candidate else None
    if finish in {"SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII", "MODEL_ARMOR"}:
        raise GenerationError("blocked", usage=usage)
    if finish == "MAX_TOKENS":
        raise GenerationError("truncated", usage=usage)
    if finish != "STOP" or not candidate.content:
        raise GenerationError("empty", usage=usage)

    text = "".join(part.text or "" for part in candidate.content.parts or [] if not part.thought)
    if not text.strip():
        raise GenerationError("empty", usage=usage)
    structured = None
    if data.mode == "json":
        try:
            parsed = StructuredReply.model_validate_json(text)
        except ValidationError:
            raise GenerationError("invalid_json", usage=usage) from None
        structured = parsed.model_dump()
        text = parsed.model_dump_json()
    return {"text": text, "structured": structured, "model": actual_model, "usage": usage}
