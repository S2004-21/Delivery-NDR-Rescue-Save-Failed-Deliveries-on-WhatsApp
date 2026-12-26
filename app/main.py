"""FastAPI entry point for Dellivery NDR Rescue."""

import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import RedirectResponse

from app.brand import BrandConfig, load_brand_config
from app.config import Settings, get_settings
from app.db import create_tables, get_session_factory, init_db
from app.jobs.reminders import ReminderScheduler
from app.logging_utils import configure_logging
from app.orchestrator import ensure_welcome_message
from app.tms.client import TMSClient
from app.tms.sync import sync_open_ndrs
from app.web.chat import router as chat_router
from app.web.console import router as console_router
from app.web.eval_hooks import router as eval_router

logger = logging.getLogger(__name__)


async def _poll_tms_forever(app: FastAPI, stop_event: asyncio.Event) -> None:
    settings: Settings = app.state.settings
    if not settings.tms_api_key:
        logger.info("TMS polling disabled (TMS_API_KEY not set)")
        return
    interval = max(60, settings.poll_interval_seconds)
    while not stop_event.is_set():
        try:
            with get_session_factory()() as db:
                synced = await sync_open_ndrs(
                    db,
                    app.state.tms_client,
                    api_key=settings.tms_api_key,
                    app_secret=settings.app_secret,
                )
                for shipment, conv, created in synced:
                    if created:
                        ensure_welcome_message(
                            db,
                            conv,
                            shipment,
                            brand=app.state.brand,
                            settings=settings,
                            scheduler=app.state.reminder_scheduler,
                        )
        except Exception:
            logger.exception("TMS background poll failed")
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval)
        except TimeoutError:
            pass


def create_app(
    settings: Settings | None = None,
    *,
    tms_client: TMSClient | None = None,
    brand: BrandConfig | None = None,
    init_schema: bool = True,
) -> FastAPI:
    cfg = settings or get_settings()
    configure_logging(cfg.log_level)
    brand_cfg = brand or load_brand_config(cfg.brand_path)
    tms = tms_client or TMSClient(
        cfg.tms_base_url,
        rate_limit_per_minute=cfg.tms_rate_limit_per_minute,
        timeout_seconds=cfg.tms_timeout_seconds,
        max_retries=cfg.tms_max_retries,
    )
    scheduler = ReminderScheduler(brand_cfg)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        init_db(cfg.database_url)
        if init_schema:
            create_tables()
        stop_event = asyncio.Event()
        tasks: list[asyncio.Task[None]] = []
        if cfg.enable_background_loops:
            tasks.append(asyncio.create_task(scheduler.run_forever(stop_event)))
            tasks.append(asyncio.create_task(_poll_tms_forever(app, stop_event)))
        try:
            yield
        finally:
            stop_event.set()
            for task in tasks:
                task.cancel()
            for task in tasks:
                try:
                    await task
                except (asyncio.CancelledError, Exception):
                    pass

    app = FastAPI(title="Dellivery NDR Rescue", version="0.1.0", lifespan=lifespan)
    app.state.settings = cfg
    app.state.brand = brand_cfg
    app.state.tms_client = tms
    app.state.reminder_scheduler = scheduler

    @app.get("/health")
    def health():
        # Deliberately does NOT query the database so Neon Postgres can sleep when idle.
        return {"status": "ok"}

    @app.get("/")
    def root():
        return RedirectResponse(url="/console", status_code=303)

    app.include_router(chat_router)
    app.include_router(console_router)
    app.include_router(eval_router)
    return app


app = create_app()
