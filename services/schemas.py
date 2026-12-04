"""Request limits and the shared structured response contract."""

from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

MODEL = "gemini-3.5-flash-lite"
BODY_LIMIT = 128 * 1024
PROMPT_LIMIT = 4_000
INSTRUCTION_LIMIT = 2_000
EXCHANGE_LIMIT = 10
CONTEXT_LIMIT = 24_000


def valid_unicode(value: str) -> str:
    value.encode("utf-8")
    return value


def nonblank(value: str) -> str:
    if not value.strip():
        raise ValueError("Text must contain non-whitespace characters.")
    return valid_unicode(value)


Prompt = Annotated[str, Field(min_length=1, max_length=PROMPT_LIMIT), AfterValidator(nonblank)]
AssistantText = Annotated[str, Field(min_length=1, max_length=CONTEXT_LIMIT), AfterValidator(nonblank)]


class StrictModel(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class Exchange(StrictModel):
    user: Prompt
    assistant: AssistantText


class ChatRequest(StrictModel):
    prompt: Prompt
    instructions: Annotated[str, Field(max_length=INSTRUCTION_LIMIT), AfterValidator(valid_unicode)] = ""
    history: list[Exchange] = Field(default_factory=list, max_length=EXCHANGE_LIMIT)
    mode: Literal["text", "json"] = "text"
    model: Literal[MODEL] = MODEL
    max_output_tokens: int = 1024
    thinking: Literal["minimal", "medium"] = "minimal"

    @model_validator(mode="after")
    def check_settings(self):
        if self.max_output_tokens not in (512, 1024, 2048):
            raise ValueError("Choose 512, 1024 or 2048 output tokens.")
        if len(self.prompt) + len(self.instructions) > CONTEXT_LIMIT:
            raise ValueError("The prompt and instructions exceed the context limit.")
        return self

    def bounded_history(self) -> tuple[list[Exchange], int]:
        remaining = CONTEXT_LIMIT - len(self.prompt) - len(self.instructions)
        included = []
        for exchange in reversed(self.history):
            size = len(exchange.user) + len(exchange.assistant)
            if size > remaining:
                break
            included.append(exchange)
            remaining -= size
        return list(reversed(included)), len(self.history) - len(included)


class StructuredReply(StrictModel):
    answer: AssistantText
    summary: AssistantText
    key_points: list[AssistantText]
