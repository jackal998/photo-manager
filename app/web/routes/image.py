"""GET /api/image — serve decoded JPEG bytes for a given source path."""

from __future__ import annotations

from pathlib import Path

import anyio.from_thread
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response

from app.web.routes._path_guard import validate_under_roots
from infrastructure.image_service import NoLongerWanted

router = APIRouter()

# Default thumbnail side when the caller omits `size`.
_DEFAULT_THUMB_SIDE = 256

# Maximum on-disk source file size (in bytes) served at full resolution
# (size=0).  Files larger than this return 413 before any decode is
# attempted so the server never tries to load a multi-hundred-MB RAW into
# RAM in a single request.  Default: 40 MiB.  Thumbnails (size > 0) are
# unaffected — their decode already runs through the ImageService tile path
# which keeps peak RAM bounded by the requested size.
_FULLRES_MAX_SOURCE_BYTES: int = 40 * 1024 * 1024  # 40 MiB


def _is_waited_for(request: Request) -> bool:
    """False once the page has dropped the picture."""
    # The first time it may only take in the request itself.
    anyio.from_thread.run(request.is_disconnected)
    return not anyio.from_thread.run(request.is_disconnected)


@router.get("/api/image")
def get_image(
    request: Request,
    path: str = "",
    size: int = _DEFAULT_THUMB_SIDE,
    quality: int = 85,
    raw: int = 0,
) -> Response:
    """Return a decoded JPEG for the requested source file.

    Declared as a plain ``def`` so FastAPI runs the whole handler in its
    worker threadpool. This is the highest-frequency route (one call per
    visible thumbnail); its path validation + ``stat()`` calls and the JPEG
    decode are all blocking, and on a NAS-backed root the stats are network
    round-trips. On ``async def`` those ran on the event loop and stalled
    every other request. See #790.

    Path validation uses THREE distinct status codes — do not collapse:
    - 400: empty or malformed path string
    - 403: path resolves outside every allowed root (traversal guard)
    - 404: path is under an allowed root but does not exist on disk, or it is a video that
      nothing here can take a picture from (``no_picture``): the page then shows its own tile
      and the first frame that the browser reads itself

    ``size == 0`` requests the full-resolution decode.  Source files
    larger than ``_FULLRES_MAX_SOURCE_BYTES`` return 413 before decoding.
    ``raw == 1`` is not supported in Phase 1 (only decoded JPEG is served).
    ``allowed_roots`` is read from ``app.state.allowed_roots``; an empty list
    means every request is 403 — secure-by-default until Phase 2 wires in
    a manifest-backed root set.
    """
    # -- 415: raw decode unsupported in Phase 1 --------------------------
    if raw:
        raise HTTPException(
            status_code=415,
            detail="raw=1 is not supported in Phase 1; only decoded JPEG is served",
        )

    # -- 400 / 403: empty/malformed/traversal guard ----------------------
    allowed_roots: list[Path] = getattr(request.app.state, "allowed_roots", [])
    resolved = validate_under_roots(path, allowed_roots)

    # -- 404: does not exist on disk -------------------------------------
    try:
        source = resolved.stat()  # the only one: each costs a trip to a network drive
    except OSError as exc:
        raise HTTPException(status_code=404, detail=f"file not found: {path!r}") from exc

    # -- 413: full-res OOM guard (size==0 only) --------------------------
    # Thumbnails (size > 0) are bounded by the requested tile size and are
    # unaffected.  For size==0 we gate on the on-disk source size BEFORE
    # any decode attempt so the server never loads a multi-hundred-MB RAW
    # file into RAM in one shot.
    if size == 0:
        file_size = source.st_size
        if file_size > _FULLRES_MAX_SOURCE_BYTES:
            raise HTTPException(
                status_code=413,
                detail={
                    "code": "file_too_large_for_full_res",
                    "file_size_bytes": file_size,
                    "limit_bytes": _FULLRES_MAX_SOURCE_BYTES,
                },
            )

    # -- Decode JPEG via image service -----------------------------------
    svc = getattr(request.app.state, "image_service", None)
    if svc is None:
        raise HTTPException(status_code=503, detail="image_service not initialised")

    # -- Source mtime for cache-key freshness (Correction #11) -----------
    # Threaded through both calls below so the same source-mtime-derived cache
    # key backs the decode AND the ETag lookup.
    source_mtime_ns = source.st_mtime_ns

    # Decode runs in this handler's own threadpool thread (plain def — the
    # whole handler is off the event loop). The WIC path inside image_service
    # internally re-dispatches to its own STA-initialised _wic_executor, so WIC
    # COM objects still run on an STA thread regardless of the caller. See #790.
    try:
        jpeg: bytes = svc.get_image_bytes(
            str(resolved), size, quality, source_mtime_ns, lambda: _is_waited_for(request)
        )
    except NoLongerWanted:
        return Response(status_code=503)
    if not jpeg:
        raise HTTPException(status_code=404, detail={"code": "no_picture"})

    # -- ETag from disk-cache file mtime_ns + size -----------------------
    # The disk-cache file itself is keyed on (path, size, source_mtime_ns), so
    # an in-place source edit resolves to a DIFFERENT cache file — freshly
    # written just now — whose own mtime naturally busts this ETag too.
    etag: str | None = None
    try:
        cache_path = svc.image_disk_cache_path(str(resolved), size, source_mtime_ns)
        st = cache_path.stat()
        etag = f'"{st.st_mtime_ns}-{st.st_size}"'
    except (OSError, AttributeError):
        # Disk cache not yet written (placeholder or in-mem hit) — skip ETag.
        pass

    # -- 304 Not Modified -------------------------------------------------
    if etag and request.headers.get("if-none-match") == etag:
        return Response(status_code=304)

    # -- Cache-Control ---------------------------------------------------
    if size and size > 0:
        # Thumbnails / previews: long public cache + stale-while-revalidate.
        cache_control = "public, max-age=86400, stale-while-revalidate=604800"
    else:
        # Full-res: shorter cache, no stale-while-revalidate (large payload).
        cache_control = "public, max-age=3600"

    headers: dict[str, str] = {"Cache-Control": cache_control}
    if etag:
        headers["ETag"] = etag

    return Response(content=jpeg, media_type="image/jpeg", headers=headers)


