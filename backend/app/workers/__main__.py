"""Standalone worker process: `python -m app.workers`. Use with JOBRADAR_SCHEDULER_ENABLED=false on the API."""
from __future__ import annotations

from apscheduler.schedulers.blocking import BlockingScheduler

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.workers.scheduler import configure


def main() -> None:
    configure_logging(get_settings().log_level)
    scheduler = BlockingScheduler(timezone="UTC")
    configure(scheduler)
    scheduler.start()


if __name__ == "__main__":
    main()
