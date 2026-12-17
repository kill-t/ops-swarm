"""装配现场调查 Worker，并管理进程持有的运行资源。"""

import asyncio
import os
import socket
from collections.abc import AsyncIterator, Callable
from contextlib import AsyncExitStack, asynccontextmanager
from datetime import datetime, timedelta

from langchain_openai import ChatOpenAI

from opsswarm.agents.workflows.live_investigation_factory import LiveInvestigationGraphFactory
from opsswarm.checkpoints import (
    CheckpointSettings,
    ensure_separate_checkpoint_database,
    open_checkpoint_saver,
)
from opsswarm.database import Database, DatabaseSettings
from opsswarm.investigation.handoff.persistence import TerminalHandoffStore
from opsswarm.investigation.live import (
    LiveChangeProvider,
    LiveInvestigationDataSource,
    LiveInvestigationSettings,
    create_live_investigation_data_source,
)
from opsswarm.investigation.persistence import InvestigationStore
from opsswarm.investigation.query_execution import ReadOnlyQueryExecutor
from opsswarm.investigation.settings import (
    LlmSettings,
    ModelPricingSettings,
    create_openai_compatible_model,
)
from opsswarm.observability import TracingRuntime, create_tracing_runtime
from opsswarm.telemetry_mcp.client import TelemetryMcpClientSettings
from opsswarm.telemetry_metrics_mcp.client import TelemetryMetricsMcpClientSettings
from opsswarm.worker.live_investigation_processor import LiveInvestigationProcessor
from opsswarm.worker.runner import InvestigationWorker
from opsswarm.worker.settings import InvestigationWorkerSettings
from opsswarm.worker.usage import ModelUsageTracker


async def _start_tracing() -> TracingRuntime:
    starting = asyncio.create_task(
        asyncio.to_thread(create_tracing_runtime, "opsswarm-investigation-worker-live")
    )
    try:
        return await asyncio.shield(starting)
    except asyncio.CancelledError as cancelled:
        # 线程仍可能创建已持有 exporter 的实例，待其返回后由本次启动负责释放。
        try:
            tracing = await starting
            await asyncio.to_thread(tracing.shutdown)
        except Exception as error:
            raise cancelled from error
        raise


def _build_investigation_ports() -> tuple[
    LlmSettings, ChatOpenAI, ModelUsageTracker, LiveInvestigationDataSource
]:
    llm_settings = LlmSettings.from_dotenv()
    if llm_settings.structured_output_method != "function_calling":
        raise ValueError("现场调查 Worker 要求 LLM_STRUCTURED_OUTPUT_METHOD=function_calling")
    usage_tracker = ModelUsageTracker(ModelPricingSettings.from_dotenv().to_pricing())
    model = create_openai_compatible_model(
        llm_settings,
        callbacks=(usage_tracker,),
        disable_retries=True,
    )
    live_settings = LiveInvestigationSettings.from_dotenv()
    if live_settings.change_provider is not LiveChangeProvider.SIMULATOR:
        raise ValueError("现场调查 Worker 需要演练环境的本地历史变更源")
    data_source = create_live_investigation_data_source(
        live_settings,
        telemetry_mcp_settings=TelemetryMcpClientSettings.from_dotenv(),
        telemetry_metrics_mcp_settings=TelemetryMetricsMcpClientSettings.from_dotenv(),
    )
    return llm_settings, model, usage_tracker, data_source


@asynccontextmanager
async def open_live_investigation_worker(
    *, clock: Callable[[], datetime], tracer_name: str
) -> AsyncIterator[tuple[InvestigationWorker, float]]:
    """提供已装配的 Worker 和配置中的轮询间隔秒数。"""
    database_settings = DatabaseSettings()
    checkpoint_settings = CheckpointSettings()
    worker_settings = await asyncio.to_thread(InvestigationWorkerSettings.from_dotenv)
    ensure_separate_checkpoint_database(
        checkpoint_settings.checkpoint_database_url,
        database_settings.database_url,
    )
    async with AsyncExitStack() as resources:
        tracing_runtime = await _start_tracing()
        resources.push_async_callback(asyncio.to_thread, tracing_runtime.shutdown)
        tracer = tracing_runtime.get_tracer(tracer_name)
        database = Database(database_settings.database_url)
        resources.push_async_callback(database.dispose)
        query_executor = ReadOnlyQueryExecutor()
        resources.callback(query_executor.close)

        llm_settings, model, usage_tracker, data_source = await asyncio.to_thread(
            _build_investigation_ports
        )
        saver = await resources.enter_async_context(
            open_checkpoint_saver(checkpoint_settings.checkpoint_database_url)
        )
        processor = LiveInvestigationProcessor(
            factory=LiveInvestigationGraphFactory(
                session_factory=database.session_factory,
                model=model,
                checkpointer=saver,
                clock=clock,
                data_source=data_source,
                query_executor=query_executor,
            ),
            model_name=llm_settings.model,
        )
        worker = InvestigationWorker(
            store=InvestigationStore(database.session_factory),
            processor=processor,
            worker_id=f"{socket.gethostname()}-{os.getpid()}"[:100],
            clock=clock,
            lease_duration=timedelta(seconds=worker_settings.lease_duration_seconds),
            processing_timeout=timedelta(seconds=worker_settings.processing_timeout_seconds),
            base_retry_delay=timedelta(seconds=worker_settings.base_retry_delay_seconds),
            max_retry_delay=timedelta(seconds=worker_settings.max_retry_delay_seconds),
            model_name=llm_settings.model,
            usage_tracker=usage_tracker,
            handoff_store=TerminalHandoffStore(database.session_factory),
            tracer=tracer,
        )
        yield worker, worker_settings.poll_interval_seconds
