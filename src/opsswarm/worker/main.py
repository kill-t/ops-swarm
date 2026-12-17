"""独立调查 Worker 的常驻与单次诊断入口。"""

import argparse
import asyncio
import logging
import signal
import sys
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

from opsswarm.database.asyncio_compat import create_selector_event_loop
from opsswarm.worker.live_investigation_runtime import open_live_investigation_worker

logger = logging.getLogger(__name__)


def utc_now() -> datetime:
    return datetime.now(UTC)


def parse_arguments(arguments: Sequence[str] | None = None) -> bool:
    """解析一次处理模式；默认作为常驻轮询进程运行。"""

    parser = argparse.ArgumentParser(description="启动 OpsSwarm 调查 Worker")
    parser.add_argument(
        "--once",
        action="store_true",
        help="至多处理一个匹配任务后退出，便于本地诊断",
    )
    return bool(parser.parse_args(arguments).once)


async def run(*, once: bool) -> bool | None:
    """运行一次或持续轮询，收到退出信号后停止领取。"""

    async with open_live_investigation_worker(clock=utc_now, tracer_name=__name__) as (
        worker,
        poll_interval_seconds,
    ):
        logger.info(
            "启动调查 Worker mode=%s poll_interval_seconds=%s",
            "once" if once else "forever",
            poll_interval_seconds,
        )
        if once:
            return await worker.run_once()
        stop_event = asyncio.Event()
        loop = asyncio.get_running_loop()
        if sys.platform != "win32":
            loop.add_signal_handler(signal.SIGTERM, stop_event.set)
            loop.add_signal_handler(signal.SIGINT, stop_event.set)
        await worker.run_forever(
            poll_interval=timedelta(seconds=poll_interval_seconds),
            stop_event=stop_event,
        )
    return None


def main(arguments: Sequence[str] | None = None) -> None:
    """默认常驻运行；Windows 显式使用 Psycopg 兼容事件循环。"""

    once = parse_arguments(arguments)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    loop_factory = create_selector_event_loop if sys.platform == "win32" else None
    try:
        processed = asyncio.run(run(once=once), loop_factory=loop_factory)
    except KeyboardInterrupt:
        return
    if once:
        print("已处理一个调查任务" if processed else "当前没有可处理的调查任务")


if __name__ == "__main__":
    main()
