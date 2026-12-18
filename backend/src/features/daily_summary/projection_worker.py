"""Keep the stored Daily Summary current outside HTTP requests."""

import logging
from contextlib import asynccontextmanager
from datetime import date, timedelta
from time import perf_counter

import anyio

import database
from config import config
from .projection import dates_between, pending_days, rebuild_day, schedule_days


logger = logging.getLogger(__name__)


async def refresh_scheduled_days(engine):
    scheduled_through = None
    while True:
        try:
            today = date.today()
            if scheduled_through != today:
                last_month = today.replace(day=1) - timedelta(days=1)
                days = list(dates_between(last_month.replace(day=1), today))
                await anyio.to_thread.run_sync(schedule_days, engine, days)
                scheduled_through = today
            days = await anyio.to_thread.run_sync(pending_days, engine, 7)
            for day in days:
                started = perf_counter()
                try:
                    result = await anyio.to_thread.run_sync(rebuild_day, engine, day)
                    logger.info("Daily Summary refresh day=%s result=%s elapsed_ms=%.1f",
                                day, result, (perf_counter() - started) * 1000)
                except Exception:
                    logger.exception("Could not refresh Daily Summary day=%s", day)
        except Exception:
            logger.exception("Could not read the Daily Summary refresh queue")
        await anyio.sleep(max(0.05, config.DAILY_SUMMARY_POLL_SECONDS))


@asynccontextmanager
async def projection_lifespan():
    if config.DAILY_SUMMARY_MODE not in {"shadow", "on"}:
        yield
        return
    async with anyio.create_task_group() as group:
        group.start_soon(refresh_scheduled_days, database.engine)
        try:
            yield
        finally:
            group.cancel_scope.cancel()
