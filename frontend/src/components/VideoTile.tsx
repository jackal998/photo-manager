// VideoTile — a single video tile inside GroupGrid.
//
// Renders row.thumbnail_url as a poster image (the /api/image endpoint falls
// through to the Shell/WIC thumbnail provider for video paths too, so this
// resolves to a real decoded frame — see infrastructure/image_service.py's
// GetImage rescue attempt, which also benefits Qt since it's shared
// infrastructure). The poster is best-effort: onError falls back to the dark
// background. A play affordance (▶ glyph) is shown over the poster (or the
// dark fallback) until the user clicks.
//
// On CLICK: mounts a native <video controls autoPlay> using the V1/V2
// mediaUrl() + transcode-fallback swap pattern (same [useTranscode,
// videoFailed, canPlay] triple as PreviewPane and FullResViewer, but scoped
// per-tile so tiles are independent). The element is registered with the
// GroupMediaProvider on mount and unregistered on unmount.
//
// The autoplay-once-per-grid guard lives in GroupMediaController (the
// controller fires playAll() after all tiles have registered). Each tile
// itself only autoplays on an explicit click (autoPlay attr on the <video>
// so the browser starts it after the element mounts).
//
// Per-tile independent transcode state satisfies the hook-rules constraint
// (no conditional hooks) because each tile is its own component instance.

import React, { useCallback, useEffect, useRef, useState } from "react";
import { mediaUrl } from "@/api/client";
import { canPlayHevc, prefersTranscodedVideo } from "@/lib/videoCapabilities";
import { noteTranscodeChosen } from "@/lib/hevcHint";
import { useGroupMedia } from "@/hooks/useGroupMedia";
import { cn } from "@/lib/utils";
import type { FileRow } from "@/api/types";

// ---------------------------------------------------------------------------
// Props
// ---------------------------------------------------------------------------

export interface VideoTileProps {
  row: FileRow;
  /** Fill the space given and show the whole picture; the name stands elsewhere. */
  isWhole?: boolean;
  /** Words for the play sign; it is then a button that the keyboard reaches. */
  playLabel?: string;
  "data-testid"?: string;
}

// ---------------------------------------------------------------------------
// VideoTile
// ---------------------------------------------------------------------------

export function VideoTile({
  row,
  isWhole = false,
  playLabel,
  "data-testid": testId,
}: VideoTileProps): React.ReactElement {
  const { register, unregister } = useGroupMedia();

  // Whether the user has clicked to mount the player yet.
  const [playerMounted, setPlayerMounted] = useState(false);

  // Whether the poster <img> failed to load — falls back to the dark
  // background (the ▶ glyph stays either way).
  const [posterFailed, setPosterFailed] = useState(false);

  // Per-tile independent transcode-fallback state — same pattern as
  // PreviewPane.tsx:62-69 and FullResViewer.tsx:76-89.
  const [useTranscode, setUseTranscode] = useState(false);
  // "Have we already spent the one allowed swap?" — see PreviewPane.tsx: once
  // the #787 hint can choose the STARTING source, useTranscode alone no longer
  // means "we already fell back".
  const [swapAttempted, setSwapAttempted] = useState(false);
  const [videoFailed, setVideoFailed] = useState(false);
  const [canPlay, setCanPlay] = useState(false);

  // Reset transcode state whenever the file path changes (e.g. grid refresh).
  useEffect(() => {
    // #787: start the memoized HEVC capability probe while the tile is still a
    // static poster, so the answer is ready by the time the user clicks.
    void canPlayHevc();
    setUseTranscode(false);
    setSwapAttempted(false);
    setVideoFailed(false);
    setCanPlay(false);
    setPosterFailed(false);
  }, [row.file_path]);

  // #869 — tell the HEVC notice when this tile's player runs the transcode.
  const transcoding = playerMounted && useTranscode;
  useEffect(() => {
    if (transcoding) noteTranscodeChosen();
  }, [transcoding]);

  // Ref to the <video> element — used to register/unregister with the context.
  const videoRef = useRef<HTMLVideoElement | null>(null);

  // Register on mount (of the <video> element), unregister on unmount.
  // The ref callback pattern ensures registration happens exactly when the
  // DOM element is available.
  const videoRefCallback = useCallback(
    (el: HTMLVideoElement | null) => {
      if (el !== null) {
        videoRef.current = el;
        register(row.file_path, el);
      } else {
        // el === null means the element is being unmounted.
        unregister(row.file_path);
        videoRef.current = null;
      }
    },
    [row.file_path, register, unregister]
  );

  // Two-attempt error handler — identical contract to PreviewPane: the first
  // error swaps to whichever source we did NOT start on, the second is
  // terminal.
  const handleVideoError = useCallback(() => {
    if (!swapAttempted) {
      setSwapAttempted(true);
      setUseTranscode((prev) => !prev);
      setCanPlay(false);
    } else {
      setVideoFailed(true);
    }
  }, [swapAttempted]);

  const handleClick = useCallback(() => {
    if (!playerMounted) {
      // The <video> is created HERE, not at tile mount, so the #787 capability
      // hint is read here too — by click time the probe started in the effect
      // above has normally resolved. "unknown" (jsdom, absent API, a throwing
      // probe) keeps the original-bytes start and the reactive error swap.
      setUseTranscode(prefersTranscodedVideo(row.file_path));
      setSwapAttempted(false);
      setPlayerMounted(true);
    }
  }, [playerMounted, row.file_path]);

  // ---------------------------------------------------------------------------
  // Render
  // ---------------------------------------------------------------------------

  return (
    <div
      data-testid={testId}
      className={cn(
        "relative overflow-hidden cursor-pointer select-none",
        isWhole ? "h-full w-full" : "aspect-square bg-neutral-900 rounded"
      )}
      onClick={!playerMounted ? handleClick : undefined}
      title={row.basename}
    >
      {!playerMounted ? (
        // Poster frame (or dark fallback on load failure) with play
        // affordance — before user clicks.
        <div className="absolute inset-0 flex items-center justify-center">
          {!posterFailed && (
            <img
              data-testid={testId ? `${testId}-poster` : undefined}
              src={row.thumbnail_url}
              alt=""
              className={cn(
                "absolute inset-0 w-full h-full",
                isWhole ? "object-contain" : "object-cover"
              )}
              draggable={false}
              onError={() => setPosterFailed(true)}
            />
          )}
          {playLabel === undefined ? (
            <span
              className="text-white text-3xl opacity-80 pointer-events-none"
              aria-label="Play video"
            >
              ▶
            </span>
          ) : (
            <button type="button" className="bt relative">
              ▶ {playLabel}
            </button>
          )}
        </div>
      ) : videoFailed ? (
        // Terminal failure state — both original and transcode streams failed.
        <div className="absolute inset-0 flex items-center justify-center">
          <span className="text-neutral-400 text-xs text-center px-2">
            Video cannot be played
          </span>
        </div>
      ) : (
        // Native video player — mounts after first click, autoPlays.
        <>
          {/* Preparing overlay while transcode is in flight */}
          {useTranscode && !canPlay && (
            <div className="absolute inset-0 flex items-center justify-center pointer-events-none z-10">
              <span className="text-neutral-400 text-xs">Preparing…</span>
            </div>
          )}
          <video
            // The inner <video> carries its own testid ("{tile-testid}-video")
            // so scenarios can target the media element directly (the outer div
            // keeps the plain {testId}). A static probe in tests/test_ui_probes.py
            // pins this contract so it can't silently re-drift.
            data-testid={testId ? `${testId}-video` : undefined}
            // key forces a full remount when src swaps to the transcode URL,
            // replicating PreviewPane:117 and FullResViewer:255 key pattern.
            key={row.file_path + (useTranscode ? ":h264" : "")}
            ref={videoRefCallback}
            src={mediaUrl(
              row.file_path,
              useTranscode ? { transcode: "h264" } : undefined
            )}
            controls
            autoPlay
            className="absolute inset-0 w-full h-full object-contain"
            onError={handleVideoError}
            onCanPlay={() => setCanPlay(true)}
          />
        </>
      )}

      {/* Filename label at the bottom */}
      {!isWhole && (
        <div className="absolute bottom-0 left-0 right-0 bg-black/60 text-white text-xs truncate px-1 py-0.5 pointer-events-none">
          {row.basename}
        </div>
      )}
    </div>
  );
}
