import logging
from contextlib import asynccontextmanager, contextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException
from starlette.middleware.cors import CORSMiddleware

from app.api.v1 import (
    activity,
    assets,
    auth,
    automations,
    backups,
    duplicates,
    feishu,
    folders,
    health,
    inbox,
    jobs,
    models,
    notifications,
    ocr,
    organize,
    search,
    settings,
    sources,
    storage,
    system,
    tags,
)
from app.core.auth import SESSION_COOKIE, Auth
from app.core.config import VERSION, Config, is_loopback
from app.core.errors import ApiError
from app.core.middleware import SecurityHeadersMiddleware
from app.core.path_guard import PathGuard
from app.database.engine import Database
from app.feishu.worker import Worker
from app.health.maintenance import Maintenance
from app.health.monitor import Monitor
from app.inbox.ingest import InboxIngestService
from app.indexer.runner import JobRunner
from app.indexer.watch import WatchManager
from app.notifications.outbox import Delivery
from app.services.asset_operations import AssetOperations
from app.services.backups import BackupService
from app.services.source_policy import reconcile_policy

PREFIX = "/api/v1"
PUBLIC = {("GET", f"{PREFIX}/health"), ("POST", f"{PREFIX}/auth/login")}
MUTATING = {"POST", "PUT", "PATCH", "DELETE"}
logger = logging.getLogger(__name__)


class QueryRedaction(logging.Filter):
    def filter(self, record):
        if isinstance(record.args, tuple) and len(record.args) == 5:
            remote, method, target, protocol, status = record.args
            if isinstance(target, str):
                record.args = remote, method, target.partition("?")[0], protocol, status
        return True


def response_for(exc: ApiError):
    return JSONResponse(exc.envelope, status_code=exc.status, headers=exc.headers)


def create_app(config: Config | None = None) -> FastAPI:
    config = config or Config.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if not config.cookie_secure and not is_loopback(config.bind_host):
            logger.warning(
                "Secure cookies are disabled for a non-loopback bind. "
                "Use HTTPS and set LIFEVAULT_COOKIE_SECURE=true."
            )
        guard = PathGuard(config)
        db = Database(config.db_path)
        try:
            db.migrate()
            reconcile_policy(db, guard)
            guard.cache_root.mkdir(parents=True, exist_ok=True)
            if guard.upload_root is not None:
                with guard.open_upload_root(create_missing=True):
                    pass
            app.state.inbox = InboxIngestService(db, guard)
            app.state.inbox.recover()
            app.state.config = config
            app.state.db = db
            app.state.guard = guard
            app.state.auth = Auth(db, config)
            app.state.auth.bootstrap()
            app.state.runner = JobRunner(db, config, guard)
            app.state.watch = WatchManager(
                db, guard, app.state.runner, inbox=app.state.inbox, config=config
            )
            app.state.feishu = Worker(db, config, guard, app.state.runner)
            app.state.operations = AssetOperations(db, guard)
            app.state.operations.recover()
            app.state.monitor = Monitor(db, config, guard, app.state.runner, app.state.feishu)
            app.state.maintenance = Maintenance(
                app.state.operations, Delivery(db, config, app.state.feishu), app.state.monitor
            )

            @contextmanager
            def restore_barrier():
                with app.state.feishu.restore_barrier(), app.state.operations.restore_barrier():
                    yield

            app.state.backups = BackupService(
                db, config.backup_dir, guard, restore_barrier=restore_barrier
            )
            app.state.runner.start()
            try:
                app.state.watch.start()
                try:
                    app.state.feishu.start()
                    app.state.maintenance.start()
                    try:
                        yield
                    finally:
                        app.state.maintenance.stop()
                finally:
                    app.state.feishu.stop()
                    app.state.watch.stop()
            finally:
                app.state.runner.stop()
        finally:
            db.engine.dispose()

    app = FastAPI(
        title="LifeVault",
        version=VERSION,
        lifespan=lifespan,
        openapi_url=f"{PREFIX}/openapi.json",
        docs_url="/docs" if config.development else None,
        redoc_url=None,
        redirect_slashes=False,
    )

    @app.exception_handler(ApiError)
    async def api_error(_, exc):
        return response_for(exc)

    @app.exception_handler(RequestValidationError)
    async def validation_error(_, exc):
        fields = [
            str(error["loc"][1])
            for error in exc.errors()
            if error["type"] != "extra_forbidden"
            and len(error["loc"]) > 1
            and isinstance(error["loc"][1], str)
        ]
        return response_for(
            ApiError(
                422,
                "VALIDATION_ERROR",
                "Request validation failed.",
                {"fields": sorted(set(fields))},
            )
        )

    @app.exception_handler(HTTPException)
    async def http_error(_, exc):
        code = {404: "NOT_FOUND", 405: "METHOD_NOT_ALLOWED"}.get(exc.status_code, "HTTP_ERROR")
        return response_for(ApiError(exc.status_code, code, str(exc.detail), headers=exc.headers))

    @app.middleware("http")
    async def protect(request: Request, call_next):
        path, method = request.url.path, request.method
        protected = (path == PREFIX or path.startswith(f"{PREFIX}/")) and (
            method,
            path,
        ) not in PUBLIC
        try:
            if protected and method != "OPTIONS":
                request.state.session = await run_in_threadpool(
                    request.app.state.auth.authenticate,
                    request.cookies.get(SESSION_COOKIE),
                    request.headers.get("X-CSRF-Token"),
                    method in MUTATING,
                )
            response = await call_next(request)
        except ApiError as exc:
            response = response_for(exc)
        except Exception:
            logger.error("A request failed unexpectedly.")
            response = response_for(
                ApiError(500, "INTERNAL_ERROR", "The request could not be completed.")
            )
        if protected or (method, path) == ("POST", f"{PREFIX}/auth/login"):
            response.headers["Cache-Control"] = "no-store"
        return response

    if config.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(config.cors_origins),
            allow_credentials=True,
            allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE"],
            allow_headers=["Content-Type", "X-CSRF-Token", "Range"],
        )

    app.add_middleware(SecurityHeadersMiddleware, api_prefix=PREFIX)

    for module in (
        system,
        auth,
        automations,
        sources,
        activity,
        assets,
        search,
        tags,
        jobs,
        settings,
        storage,
        duplicates,
        feishu,
        folders,
        health,
        inbox,
        backups,
        models,
        notifications,
        ocr,
        organize,
    ):
        app.include_router(module.router, prefix=PREFIX)

    access_logger = logging.getLogger("uvicorn.access")
    if not any(isinstance(filter_, QueryRedaction) for filter_ in access_logger.filters):
        access_logger.addFilter(QueryRedaction())
    return app


app = create_app()
