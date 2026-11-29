"""APScheduler wiring. Runs inside the API process by default (JOBRADAR_SCHEDULER_ENABLED=true) or as a
separate worker process: `python -m app.workers`."""
from __future__ import annotations

import logging

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.schedulers.base import BaseScheduler

from app.workers.jobs import collection_tick, delivery_tick, maintenance_tick, retention_tick

logger = logging.getLogger("jobradar.scheduler")


def configure(scheduler: BaseScheduler) -> BaseScheduler:
    common = {"max_instances": 1, "coalesce": True, "misfire_grace_time": 300}
    # Sources carry their own poll intervals (default 15 min); this tick only polls sources that are due.
    scheduler.add_job(collection_tick, "interval", seconds=60, id="collect", **common)
    scheduler.add_job(delivery_tick, "interval", seconds=30, id="deliver", **common)
    scheduler.add_job(maintenance_tick, "interval", minutes=15, id="maintenance", **common)
    scheduler.add_job(retention_tick, "interval", hours=24, id="retention", **common)
    return scheduler


def start_background() -> BackgroundScheduler:
    scheduler = BackgroundScheduler(timezone="UTC")
    configure(scheduler)
    scheduler.start()
    logger.info("background scheduler started")
    return scheduler
