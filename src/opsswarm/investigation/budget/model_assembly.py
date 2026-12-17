"""记录现场模型调用中可公开核对的实际装配。"""

from hashlib import sha256
from typing import Annotated, Any, Literal

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_openai import ChatOpenAI
from pydantic import Field, computed_field

from opsswarm.investigation.loop.contracts import AnyModelInput
from opsswarm.investigation.tasks.contracts import TaskModel
from opsswarm.investigation.working_summary.hashing import canonical_json_bytes

Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class ModelAssembly(TaskModel):
    version: Literal["model-assembly-v1"] = "model-assembly-v1"
    adapter: Literal["ChatOpenAI"] = "ChatOpenAI"
    model_name: str = Field(min_length=1, max_length=200)
    temperature: float | None = Field(allow_inf_nan=False)
    thinking_mode: Literal["enabled", "disabled"] | None
    completions: int | None
    max_retries: int | None
    streaming: bool
    max_completion_tokens: int = Field(ge=1, le=32768)
    parallel_tool_calls: bool | None
    structured_output_method: Literal["json_schema", "json_mode", "function_calling"]
    prompt_version: str = Field(min_length=1, max_length=100)
    context_version: str | None
    system_prompt_sha256: Digest
    tool_schema_sha256: Digest
    middleware: tuple[str, ...]

    @computed_field  # type: ignore[prop-decorator]
    @property
    def sha256(self) -> str:
        return _hash(self.model_dump(mode="json", exclude={"sha256"}))


def _hash(value: object) -> str:
    return sha256(canonical_json_bytes(value)).hexdigest()


def capture_model_assembly(
    model: BaseChatModel,
    inputs: AnyModelInput,
    *,
    max_completion_tokens: int,
    prompt_version: str,
    context_version: str | None,
    bound_tool_schema: dict[str, Any],
    parallel_tool_calls: bool | None = None,
    middleware: tuple[str, ...] = (),
) -> ModelAssembly | None:
    if not isinstance(model, ChatOpenAI):
        return None
    # 只读取现行 Worker 支持的设置；不序列化模型、SDK 配置或任意 extra_body。
    thinking = (model.extra_body or {}).get("thinking")
    mode = thinking.get("type") if isinstance(thinking, dict) else None
    return ModelAssembly(
        model_name=model.model_name,
        temperature=model.temperature,
        thinking_mode=mode if mode in ("enabled", "disabled") else None,
        completions=model.n,
        max_retries=model.max_retries,
        streaming=model.streaming,
        max_completion_tokens=max_completion_tokens,
        parallel_tool_calls=parallel_tool_calls,
        structured_output_method=inputs.structured_output_method,
        prompt_version=prompt_version,
        context_version=context_version,
        system_prompt_sha256=_hash(
            [message.content for message in inputs.messages if message.role == "system"]
        ),
        tool_schema_sha256=_hash(bound_tool_schema),
        middleware=middleware,
    )
