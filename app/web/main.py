"""FastAPI application factory for the photo-manager web API.

Phase 1 scope: SCAN API (POST /api/scan + SSE + cancel) + GET /api/health
              + GET /api/image (Phase 1b).
Phase 3 scope: SPA static mount (frontend/dist) served from "/".
"""

from __future__ import annotations

import asyncio
import atexit
import os
import sys
import threading
from contextlib import asynccontextmanager
from collections.abc import AsyncGenerator, Callable
from pathlib import Path
from typing import Any, Optional

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from starlette.responses import Response

from app.web.registry import registry
from app.web.routes.action import router as action_router
from app.web.routes.cleaning import router as cleaning_router
from app.web.routes.execute import router as execute_router
from app.web.routes.fs import router as fs_router
from app.web.routes.health import router as health_router
from app.web.routes.i18n import router as i18n_router
from app.web.routes.image import router as image_router
from app.web.routes.library import PhotosAnswer, router as library_router
from app.web.routes.media import router as media_router
from app.web.routes.review import router as review_router
from app.web.routes.scan import router as scan_router
from app.web.routes.search import router as search_router
from app.web.routes.settings import router as settings_router
from core.app_service.library_pictures import PictureMaker
from core.app_service.search import Search
from infrastructure.housekeeping import clean_up, trim_logs
from infrastructure.library import Library
from infrastructure.logging import get_delete_log_directory, get_log_directory
from infrastructure.made_pictures import MadePictures
from infrastructure.model_files import ModelFiles
from infrastructure.settings import load_settings


def _copy_of(library: Library) -> Callable[[], int]:
    """For what people said since the last scan. It frees nothing."""
    def copy() -> int:
        library.copy()
        return 0
    return copy


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Application lifespan: startup init + graceful shutdown.

    Startup:
    - Loads the same settings.json the Qt entry point loads and passes it
      to both media services, so the web client honours the user's
      configured cache directories (#874).
    - Constructs a shared ImageService and stores it on app.state.
    - Unregisters the atexit drain for _drain_wic_executor so the Qt
      process path's safety-net remains in place for the Qt app while
      the FastAPI process owns its own explicit drain on shutdown.
    - Sets app.state.allowed_roots = [] (secure-by-default; Phase 2
      wires in a manifest-backed root set).

    Shutdown (the finally block after yield):
    - Requests cancel on all running scan tasks and joins their threads
      (short timeout) so the SSE bus never calls call_soon_threadsafe
      on a closed loop. The P1a try/except is the safety net; this is
      the clean primary shutdown path.
    - Drains the WIC executor (CoUninitialize + shutdown).
    """
    import infrastructure.image_service as _img_svc_mod
    import infrastructure.transcode_service as _transcode_svc_mod

    # Startup ----------------------------------------------------------------
    # Both services read their cache directory from settings.json
    # (thumbnail_disk_cache_dir / video_transcode_cache_dir); constructing
    # them with no settings silently pinned every web cache to the default
    # %LOCALAPPDATA%/PhotoManager path (#874). load_settings() is the single
    # resolver (#882) — the same settings.json every route reads, next to the
    # executable in a frozen build. A missing file yields an empty
    # JsonSettings, so the defaults are unchanged on a fresh install.
    settings = load_settings()
    transcode_service = _transcode_svc_mod.TranscodeService(settings)
    app.state.transcode_service = transcode_service
    image_service = _img_svc_mod.ImageService(settings, first_frame=transcode_service.first_frame)
    app.state.image_service = image_service
    # asyncio.Lock for POST /api/execute — prevents concurrent destructive
    # operations from racing on the same manifest.  Created during startup
    # (not at import time) so it is always bound to the running event loop.
    #
    # SINGLE-WORKER REQUIREMENT: asyncio.Lock is per-process.  If the app
    # were run with multiple uvicorn workers (workers > 1), each worker
    # process would have its own independent lock and concurrent executes
    # across processes would NOT be serialised.  This app MUST run with a
    # single worker (uvicorn default; no --workers flag).  Do not add a
    # workers= argument to uvicorn.run() below unless it is kept at 1.
    app.state.execute_lock = asyncio.Lock()
    library, small_pictures = Library(), MadePictures()
    app.state.library = library
    app.state.small_pictures = small_pictures
    app.state.picture_maker = PictureMaker(
        library, small_pictures, image_service.make,
        is_busy=lambda: registry.running_count() > 0, is_deleting=app.state.execute_lock.locked,
        tell=lambda: app.state.search.look_again(),
        make_moments=transcode_service.moments, wants_moments=lambda: app.state.search.wants_moments,
    )
    app.state.search = Search(
        library, small_pictures, ModelFiles(),
        is_busy=lambda: registry.running_count() > 0 or app.state.picture_maker.is_behind(),
        ask_for_more=app.state.picture_maker.look_again, letters_first=app.state.picture_maker.is_reading_letters,
    )
    app.state.picture_maker.letters = app.state.search.letters
    app.state.search.resume()
    app.state.picture_maker.look_again()
    app.state.photos_answer = PhotosAnswer(library, small_pictures)
    threading.Thread(target=app.state.photos_answer.prepare, name="first-photos", daemon=True).start()
    # On its own thread: the window must not wait for it.
    threading.Thread(
        target=clean_up,
        args=(
            image_service.trim_disk_cache,
            transcode_service.trim_disk_cache,
            _copy_of(library),
            lambda: trim_logs(Path(get_log_directory()), Path(get_delete_log_directory())),
        ),
        name="clean-up",
        daemon=True,
    ).start()
    app.state.allowed_roots = []
    # The list files opened since the start; see _path_guard.validate_manifest.
    app.state.opened_lists = set()

    # Prevent double-drain: we own the drain explicitly in the finally block.
    # The atexit.register in image_service.py is the safety net for the Qt
    # process path; we remove it here so a clean FastAPI shutdown doesn't
    # call it twice.
    atexit.unregister(_img_svc_mod._drain_wic_executor)

    try:
        yield

    finally:
        # A clearing ends after the file it is at.
        cleaning = getattr(app.state, "cleaning", None)
        if cleaning is not None:
            cleaning.stop.set()

        app.state.search.end()
        app.state.picture_maker.end()

        # Shutdown: graceful scan cancel + join ---------------------------------
        with registry._lock:
            running = [
                t for t in registry._tasks.values() if t.status == "running"
            ]

        for task in running:
            task.cancel_token.request()

        for task in running:
            if task.thread is not None and task.thread.is_alive():
                task.thread.join(timeout=5.0)

        # Drain the WIC executor (CoUninitialize + shutdown).
        _img_svc_mod._drain_wic_executor()


_DEFAULT_FRONTEND_DIST = (
    Path(__file__).resolve().parents[2] / "frontend" / "dist"
)


class _PageFiles(StaticFiles):
    """The built frontend. The page itself is checked for a newer version on every load.

    Without a header a browser may open its cached copy for days, and after an
    update that copy names scripts that no longer exist. The scripts and styles
    carry a hash in their name, so they need no check.
    """

    def file_response(self, *args: Any, **kwargs: Any) -> Response:
        response = super().file_response(*args, **kwargs)
        if str(args[0]).endswith(".html"):
            response.headers["Cache-Control"] = "no-cache"
        return response


def create_app(frontend_dist: Optional[Path] = None) -> FastAPI:
    """Return a configured FastAPI application.

    Parameters
    ----------
    frontend_dist:
        Path to the built frontend ``dist/`` directory.  When *None* (the
        default) the factory resolves the path relative to this file:
        ``<repo-root>/frontend/dist``.  Pass an explicit path in tests to
        control whether the SPA static mount is active without relying on the
        presence of a real build.

        If the resolved dist has no ``index.html`` (the frontend has not been
        built) the SPA mount is skipped in dev/tests, so the factory never
        raises on a missing or half-built frontend there.  In a FROZEN build
        (PyInstaller, ``sys.frozen``) the same condition is a packaging bug —
        the exe would boot to a dead page with no clue — so it raises loudly
        instead (#772).  API routers are always registered before the mount
        so ``/api/*`` routes always take precedence.
    """
    dist = frontend_dist if frontend_dist is not None else _DEFAULT_FRONTEND_DIST

    app = FastAPI(
        title="photo-manager web API",
        version="0.1.0",
        lifespan=_lifespan,
    )

    # CORS is enabled only in dev mode so the Vite dev server (port 5173) can
    # reach the API (port 8765).  Production is same-origin; no CORS needed.
    if os.environ.get("PHOTO_MANAGER_DEV_MODE") == "1":
        app.add_middleware(
            CORSMiddleware,
            allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
            allow_methods=["GET", "POST", "PATCH", "OPTIONS"],
            allow_headers=["*"],
            allow_credentials=False,
        )

    # Origin/Host CSRF guard on every mutating route (#662): refuses
    # DNS-rebound Hosts and cross-origin browser writes with 403. Added
    # AFTER CORSMiddleware so it wraps OUTSIDE it — a refused request is
    # answered by the guard directly and never earns CORS headers; safe
    # methods (incl. preflight OPTIONS) pass straight through.
    from app.web.security import OriginHostGuard

    app.add_middleware(OriginHostGuard)

    # API routers are registered FIRST so /api/* always wins over the SPA mount.
    app.include_router(health_router)
    app.include_router(scan_router)
    app.include_router(image_router)
    app.include_router(media_router)
    app.include_router(library_router)
    app.include_router(search_router)
    app.include_router(review_router)
    app.include_router(settings_router)
    app.include_router(fs_router)
    app.include_router(execute_router)
    app.include_router(cleaning_router)
    app.include_router(action_router)
    app.include_router(i18n_router)

    # SPA static mount — only when a built dist with an index.html exists.
    # Guarded on index.html (not just the directory) so a half-built or empty
    # dist never mounts a non-servable StaticFiles (html=True needs index.html).
    if (dist / "index.html").exists():
        app.mount("/", _PageFiles(directory=str(dist), html=True), name="spa")
    elif getattr(sys, "frozen", False):
        # Frozen exe with no bundled SPA = broken release artifact. Silent
        # skip here means a WebView2 window on a blank page with no error
        # anywhere — fail loud at startup instead (#772).
        raise RuntimeError(
            f"Bundled frontend is missing: {dist / 'index.html'} not found. "
            "This build is broken — rebuild the release with `npm run build` "
            "before PyInstaller so frontend/dist ships inside the bundle."
        )

    return app


if __name__ == "__main__":  # pragma: no cover - script entry; uvicorn.run needs a live server
    import uvicorn

    uvicorn.run(
        "app.web.main:create_app",
        factory=True,
        host="127.0.0.1",
        port=8765,
        reload=False,
    )
