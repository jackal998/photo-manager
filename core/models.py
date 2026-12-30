"""Core domain models for photo records and groups."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime


@dataclass(slots=True)
class PhotoRecord:
    """A single photo row loaded from a manifest."""

    group_number: int
    is_mark: bool
    is_locked: bool
    folder_path: str
    file_path: str
    capture_date: datetime | None
    modified_date: datetime | None
    file_size_bytes: int
    # New canonical dates
    creation_date: datetime | None = None
    shot_date: datetime | None = None
    # The digits of ``shot_date`` below a second, as the camera wrote them. Text: "05"
    # is not "5". None when it wrote none, and in lists made before #820.
    shot_subsec: str | None = None
    gps_latitude: float | None = None
    gps_longitude: float | None = None
    pixel_height: int | None = None
    pixel_width: int | None = None
    dpi_width: int | None = None
    dpi_height: int | None = None
    orientation: int | None = None
    # Scanner classification (populated when loaded from manifest)
    action: str = ""
    # User's planned file operation (delete | keep | "" = undecided)
    user_decision: str = ""
    hamming_distance: int | None = None
    # Perceptual hash hex string (16 chars / 64 bits via imagehash). Used
    # at render time (#253) to recompute the Similarity % against the
    # *displayed* Ref winner, which can diverge from the scanner's anchor
    # after #241's score-aware Ref pick. None for videos, RAW-only rows,
    # and rows from manifests that pre-date the phash column.
    phash: str | None = None
    # Keep-worthiness score in [0.0, 1.0] (#187). None for isolated rows
    # (no peers to score against) and Live Photo MOV passengers (inherit
    # their HEIC's decision). Computed at scan time by scanner.scoring;
    # re-computable without re-scan via ManifestRepository.rescore().
    score: float | None = None
    # Per-dimension scoring signals (#187 raw inputs, surfaced by #680).
    # Types and defaults mirror scanner.dedup.ManifestRow and the manifest
    # columns exactly, so the same value means the same thing at every hop:
    #   exif_tag_count — INTEGER (nullable). None = the extended exiftool
    #     census pass did not run for this file; 0 = it ran and found none.
    #   gps_present / xmp_derived — INTEGER NOT NULL DEFAULT 0, so the DB
    #     cannot express "unknown"; they are plain bools here for the same
    #     reason. False therefore reads as "no GPS / not a derivative" and,
    #     on a manifest written before #187 added the columns, also as "never
    #     measured" — a pre-existing conflation of the storage layer, not one
    #     introduced here.
    # Unlike ``score`` these are independent of grouping: they are populated
    # by extraction, so an unscored row (score=None) still carries them.
    exif_tag_count: int | None = None
    gps_present: bool = False
    xmp_derived: bool = False
    # #517 — scan-time match confidence: "high" (dHash agrees or SHA-exact),
    # "low" (pHash-only), None for non-duplicate rows and pre-#517 manifests.
    # Read by "Keep best" to honour the aggressive-delete gate, and served
    # to the web review tree (#1047) so the badge tooltip can say how sure.
    match_confidence: str | None = None
    # How alike this row and its group's Ref look, 0-100, measured at the end
    # of the scan (scanner/similarity.py); 100 on the Ref it was measured
    # against. None for rows that could not be measured, and for every row
    # of an older manifest.
    similarity: int | None = None
    # Set only when a burst joined this row's group: rows with the same value are
    # the ones their pictures alone would group (scanner/dedup.py, GROUPING 20).
    content_group_id: str | None = None
    # SHA-256 of the file's bytes; None when the scan could not read the file.
    source_hash: str | None = None
    # The ``source_hash`` of every photo that this one is another shot than, as a comparison
    # of the pictures found (scanner/two_shots.py).
    other_shots: frozenset[str] = frozenset()
    # Apple ContentIdentifier: a Live Photo's still and video carry the same one.
    content_identifier: str | None = None
    # A video whose photo (same folder, same ContentIdentifier) was skipped: the photo
    # stays on the disk, although it is in the review no more.
    photo_skipped: bool = False
    # The user decided this row's whole group; the same on every row of it.
    group_handled: bool = False
    # The classifier's reason for this row's grouping (dedup's reason string,
    # e.g. "near-duplicate (hamming=3)" or "unique"); "" when the manifest
    # predates the column or the row is ungrouped. Served to the web tree.
    reason: str = ""


@dataclass(slots=True)
class PhotoGroup:
    """A collection of photo records grouped by `group_number`."""

    group_number: int
    items: list[PhotoRecord] = field(default_factory=list)
    is_expanded: bool = False

    @property
    def is_listed(self) -> bool:
        """False: one marked file that the way of grouping in use leaves alone. Execute
        runs its mark, so it is counted and named, but it is in no group of the list."""
        return self.group_number >= 0

    @property
    def is_handled(self) -> bool:
        """The user has decided the whole group. A wide group is handled when each of its
        parts is: a part can be answered by itself, in a stricter way of grouping."""
        return bool(self.items) and all(item.group_handled for item in self.items)
