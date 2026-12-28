"""Housekeeping jobs: log retention (DPDP), nightly crawl scheduling for local/dev runs."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import structlog
from sqlalchemy import delete, null, update

from saarthi.runtime import Runtime
from saarthi.storage.db import CrawlEvent, Interaction, NudgeLog, RequestTrace

log = structlog.get_logger(__name__)


async def purge_old_records(rt: Runtime) -> dict[str, int]:
    cutoff = datetime.now(UTC) - timedelta(days=rt.settings.log_retention_days)
    async with rt.db.session() as s:
        a = (await s.execute(delete(Interaction).where(Interaction.at < cutoff))).rowcount or 0
        await s.execute(delete(RequestTrace).where(RequestTrace.at < cutoff))
        old = datetime.now(UTC) - timedelta(days=rt.settings.trace_detail_days)
        await s.execute(update(RequestTrace).where(RequestTrace.at < old).values(detail=null()))
        b = (await s.execute(delete(NudgeLog).where(NudgeLog.shown_at < cutoff))).rowcount or 0
        c = (await s.execute(delete(CrawlEvent).where(CrawlEvent.at < cutoff - timedelta(days=60)))).rowcount or 0
    log.info("retention.purged", interactions=a, nudges=b, crawl_events=c)
    return {"interactions": a, "nudges": b, "crawl_events": c}


def start_scheduler(rt: Runtime):  # type: ignore[no-untyped-def]
    """In-process scheduler for single-node deployments. AWS uses EventBridge Scheduler instead."""
    from apscheduler.schedulers.asyncio import AsyncIOScheduler
    from apscheduler.triggers.cron import CronTrigger

    from saarthi.ingest.job import CrawlJob
    from saarthi.ingest.pipeline import IngestPipeline
    from saarthi.ingest.update import check

    sched = AsyncIOScheduler(timezone="UTC")

    async def nightly() -> None:
        try:
            # Page by page beside customers, and only what AU changed: never a whole-site build in the API process.
            plan = await check(rt)
            job = rt.crawl_job = CrawlJob(rt.settings, started_by="schedule", customers=lambda: rt.asking)
            await IngestPipeline(rt).update(plan.entries(), trigger="schedule", scope="new and changed pages", job=job)
        except Exception:
            log.exception("schedule.crawl_failed")
        await purge_old_records(rt)

    sched.add_job(nightly, CronTrigger.from_crontab(rt.settings.crawl_schedule_cron), id="nightly", max_instances=1, coalesce=True)
    sched.start()
    log.info("scheduler.started", cron=rt.settings.crawl_schedule_cron)
    return sched
