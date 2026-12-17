"""事故问答 Worker 装配。"""

import asyncio
import json
import signal
import sys
from contextlib import suppress

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from pydantic import ValidationError

from opsswarm.database import Database, DatabaseSettings
from opsswarm.database.asyncio_compat import create_selector_event_loop
from opsswarm.investigation.budget.model_settings import ModelBudgetSettings
from opsswarm.investigation.budget.reported_usage import parse_budgeted_usage
from opsswarm.investigation.qa.contracts import OUTPUT_TOKENS, ModelAnswer
from opsswarm.investigation.qa.store import QuestionStore
from opsswarm.investigation.qa.worker import INSTRUCTIONS, Model, QuestionWorker, Reply
from opsswarm.investigation.settings import (
    LlmSettings,
    ModelPricingSettings,
    create_openai_compatible_model,
)
from opsswarm.investigation.tasks.queries import CollaborationQueries


def create_question_model(model: BaseChatModel, context_window_tokens: int) -> Model:
    schema = ModelAnswer.model_json_schema()
    overhead = len(json.dumps(schema).encode()) + len(INSTRUCTIONS.encode()) + OUTPUT_TOKENS + 1024
    sender = model.with_structured_output(
        schema,
        method="function_calling",
        include_raw=True,
        max_completion_tokens=OUTPUT_TOKENS,
    )

    async def generate(context: str) -> Reply:
        if len(context.encode("utf-8")) + overhead > context_window_tokens:
            raise ValueError("问答材料超过模型窗口")
        reply = await sender.ainvoke([SystemMessage(INSTRUCTIONS), HumanMessage(context)])
        raw = reply.get("raw")
        usage = parse_budgeted_usage(
            raw.response_metadata.get("token_usage") if isinstance(raw, AIMessage) else None
        )
        try:
            parsed = ModelAnswer.model_validate(reply.get("parsed"))
        except ValidationError:
            return None, usage
        return parsed, usage

    return generate


async def run() -> None:
    settings = LlmSettings()
    profile = ModelBudgetSettings().to_profile(settings, ModelPricingSettings().to_pricing())
    if profile is None or profile.structured_output_method != "function_calling":
        raise ValueError("事故问答需要已配置的结构化模型档案")
    model = create_question_model(
        create_openai_compatible_model(settings, disable_retries=True),
        profile.context_window_tokens,
    )
    database = Database(DatabaseSettings().database_url)
    stop = asyncio.Event()
    if sys.platform != "win32":
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, stop.set)
    worker = QuestionWorker(
        QuestionStore(database.session_factory),
        CollaborationQueries(database.session_factory),
        model,
    )
    try:
        while not stop.is_set():
            if not await worker.run_once():
                with suppress(TimeoutError):
                    await asyncio.wait_for(stop.wait(), timeout=1)
    finally:
        await database.dispose()


if __name__ == "__main__":
    with suppress(KeyboardInterrupt):
        asyncio.run(
            run(), loop_factory=create_selector_event_loop if sys.platform == "win32" else None
        )
