# Testing strategy

Three layers, each catching a different class of bugs. CI covers two of
them; layer 2 runs locally, on demand. This document is the canonical
answer to "what's covered, what's not, why, and what's the residual
risk."

---

## The three layers

| Layer | What it catches | Where it runs | Status |
|---|---|---|---|
| **1 — Unit** (mocks + pure logic) | Refactoring bugs, contract violations, dispatch errors, parser logic | CI (`pytest`) on every commit + local | Solid (~500 tests) |
| **2 — Integration** (real `exiftool`, real `send2trash`, real `rawpy`/`pillow-heif` decoders) | Boundary error modes that are hard to reproduce through the UI | Local only (skip when binaries absent); not on `windows-latest` | **On-demand. No maintained suite — boundaries are covered at the happy-path level by layer 3 with real fixtures.** Add a layer-2 spot-test reactively when a specific bug surfaces. |
| **3 — QA / E2E** (the real app) | Label drift, state-transition bugs, layout regressions, end-user flow failures | `web-eval-gates.yml` on **every** PR (Playwright `qa/web/scenarios/`, plus web-dom-probe / qa-parity-counter / bench-sanity); locally `python -m qa.web._batch` | **BLOCKING** since [PR #817](https://github.com/jackal998/photo-manager/pull/817) ([#773](https://github.com/jackal998/photo-manager/issues/773)); 71/71 scenarios per `check_qa_parity.py --phase 4` — this is what guarantees the shared backend (`core/`, `scanner/`, `infrastructure/`) is exercised end-to-end on every PR |

The per-file coverage gate (`scripts/check_coverage_per_file.py`) measures
**layer 1 only**. Floor is **70%**. Files with logic that's only reachable
from layers 2 or 3 belong in `[tool.coverage.run] omit` in `pyproject.toml`,
each with a comment naming the layer that DOES cover them.

### What each layer can and cannot catch

**Layer 1 — Unit tests**
- *Catches:* "Did we change the shape of our own code in a way that
  breaks dispatch / parsing / state machines?"
- *Misses:* Anything where our mock disagrees with the real third-party
  behavior. (Example: if exiftool changes its `-stay_open` protocol, our
  mock-based ExiftoolProcess tests still pass, but real users break.)

**Layer 2 — Integration tests** (on-demand, not maintained as a suite)
- *Why on-demand:* the boundary count here is small (`exiftool`,
  `send2trash`, `rawpy`, `pillow-heif`) and stable. Layer 3
  (qa-explore) already exercises every boundary on the happy path
  using real fixtures. A maintained layer-2 suite would mostly
  duplicate that coverage.
- *When to add:* a specific boundary bug surfaces — e.g. exiftool
  ships a breaking protocol change, `send2trash` fails on a locked
  file, `rawpy` chokes on a real-world DNG that qa-explore can't
  conveniently set up. Each spot-test then lives forever as a
  regression guard.
- *Catches (when present):* the specific failure mode the test was
  written for. Boundary error paths that are painful to trigger
  through the UI go here.
- *Misses:* anything you haven't written a spot-test for. By design.

**Layer 3 — QA scenarios** (`/qa-explore`)
- *Catches:* The button text changed. The menu item is no longer
  greyed out pre-manifest. The status bar shows the wrong count. The
  Ref row is at the bottom of its group.
- *Misses:* Anything not exercised by the scripted scenario path.

**Probes** (`tests/test_source_probes.py` + `tests/test_web_dom_probes.py`
+ sNN soft-probe blocks)
- Cross-cutting structural invariants that *every* layer above misses
  by design — added in [#243](https://github.com/jackal998/photo-manager/issues/243).
- *Catches:* "Did the dialog dropdown drift from the tree columns?",
  "Did a testid in `frontend/src/testids.ts` drift from the driver
  constant that looks it up?", "Did a translation ship as an English
  passthrough?", "Are two equivalent menu paths reaching the same
  destructive surface?".
- *Why a separate layer:* scenario drivers replay one canonical path
  each. Probes inspect a structural relationship — a single probe
  catches a whole class of drift across many surfaces.
- *Two flavours:*
  - Static probes (`tests/test_web_dom_probes.py`) — AST / TS / YAML
    inspection, run as pytest in CI. Use `@pytest.mark.xfail(strict=True)`
    so CI tolerates known-bug probes today and flips red the moment
    the fix lands without removing the marker.
  - Live soft-probes (extension blocks in `qa/web/scenarios/sNN_*.py`) —
    DOM inspection for runtime state, piggy-backing on an existing
    scenario's setup. Use a `print("probe_status: …")` pattern
    instead of `failures.append` so the batch stays green until the
    bug is fixed; the comment block documents the one-line upgrade to
    a hard failure.

A bug in production likely lives at **a layer not currently asserted**.
Knowing which layer you're skimping on is more important than the headline
coverage number.

---

## Per-module coverage map

Numbers from the most recent green CI run on master. **Layer 1 %** is the
unit-test coverage; **omit** means the file is intentionally not measured
at layer 1 (cell value points at where it IS covered). **Residual risk**
calls out what would be uncaught even with a green CI.

### `scanner/`

| Module | Layer 1 | Layer 2 (integration) | Layer 3 (qa-explore) | Residual risk |
|---|---|---|---|---|
| `scanner/exif.py` | 97% (uses `-j -G` JSON output; mocks emit realistic JSON shape via `_make_mock_et`. Records bind to paths by `SourceFile` identity, not position — drift bug class structurally impossible. Static fixtures in `tests/fixtures/exiftool_outputs/` snapshot real exiftool JSON output for the edge-case + mixed-format batches. PR 2 of #187 added `batch_read_extracts` for the scoring-signal census — GPS, XMP-DerivedFrom, EXIF/QuickTime census tags (`XMP:Rating` is queried as a census-completeness tag only; #786 dropped its dead value field — parsed since #187, never consumed) — same `-j -G` shape, `-fast` dropped because GPS/XMP live past the first IFD. #786 also added `extract_pil_scoring_signals` — the in-memory JPEG-only equivalent of the same signals, ported from the hasher's already-open PIL Image (no second file-open). Date fallback is the EXACT `_JSON_DATE_KEYS` EXIF-portion precedence: EXIF:DateTimeOriginal -> XMP:DateTimeOriginal -> EXIF:CreateDate -> XMP:CreateDate (a fresh-context review caught a HIGH: the first cut only checked the two EXIF tags and silently dropped the date for any JPEG whose date lives only in XMP; fixed same-PR with `_xmp_tag_value`/`_xmp_date_string` converting XMP's ISO-8601 dates to the EXIF colon format before reusing `parse_exif_date`). Layer 1: `TestExtractPilScoringSignalsDateChain/Gps/Census`, `TestXmpHasLocalName`, `TestXmpTagValueAndDateString`, `TestInMemoryJpegWiring` in `tests/test_scanner_exif.py` (synthetic PIL images, no exiftool). Layer 2: `tests/integration/test_scanner_exif_parity.py` (`@pytest.mark.integration`, skip-if-missing exiftool) proves field-for-field parity (now including `exif_date_tag`) against REAL exiftool on every `qa/sandbox/exif-edge/*.jpg` + `scoring-mixed/*.jpg` fixture plus three test-time-generated files (full 14-tag census, real Lightroom-style `xmpMM:DerivedFrom`, XMP-only date with no EXIF date tags — the regression fixture for the HIGH above).) | spot-add only | s01, s04, s06, s08, s42 (real exiftool, happy path + scoring signals) | exiftool protocol drift between versions. Static fixtures will fail loudly if the JSON shape changes — that's the early-warning. The uncovered lines are a defensive `except` in the stderr drain thread (race during process close). Residual risk on the in-memory JPEG path: the XMP parity fixtures are synthetic (PIL-saved packets, not a real Lightroom/Photoshop export) — a real derivative file's XMP byte-level shape (different quoting/whitespace/nesting) could still surprise `_xmp_has_local_name`, though its XML-parse-first-then-substring-fallback design is deliberately tolerant of shape variation. HEIC stays on exiftool — pillow-heif exposes no `"xmp"` info key for any real fixture in this repo's corpus, so xmp_derived parity for HEIC couldn't be verified against real data (see `hasher._INMEMORY_EXIF_TYPES`). #820 added `SubSecTimeOriginal` / `OffsetTimeOriginal` on BOTH paths (exiftool selectors + PIL tag ids `0x9291` / `0x9011`), pinned at layer 1 by `TestSubsecExiftoolPath` and `TestSubsecPilBypassPath`. No layer shifted. The load-bearing case is a **type** one, measured rather than assumed: exiftool's `-j` returns SubSec as a JSON *int* for 728 of 824 real dated NAS files and as a *str* only for the 96 carrying a leading zero, so `_subsec_text` coerces with `str()` — an `isinstance(..., str)` guard would silently drop 88 % of them, and the leading zero is significant (`"05"` is 50 ms). Residual risk: real-exiftool parity for these two tags is not in the layer-2 parity fixture, because no `qa/sandbox/` file carries them; the evidence is the live NAS probe recorded in the #820 PR, not a checked-in fixture. **JPEG Live identity:** `apple_maker_note_content_id` parses the Apple MakerNote for the ContentIdentifier in the in-memory pass (no exiftool for any JPEG), pinned at layer 1 by `tests/test_jpeg_live_identity.py` (synthetic notes in both byte orders, a real JPEG round trip, and a no-exiftool pipeline run); parity with exiftool was measured on a real library (32 of 32 JPEG stills with an identifier, 300 of 300 without), not kept as a fixture. |
| `scanner/media_extract.py` | 100% | — | s42 (via the scan pipeline) | very low — canonical extraction schema for #187. Three-state sentinel convention (`None`=not attempted, `False`=checked-absent, `True`/value=present) is the load-bearing contract; pinned by tests in `tests/test_media_extract.py` and `test_batch_read_extracts_gps_present_false_when_no_gps_tags`. #786 removed the dead, unit-tested-only `merge_extracts()` combinator (its exif_date precedence contradicted the pipeline's real precedence — PIL wins, exiftool/in-memory-JPEG only backfills `None`, see `scanner/dedup.py::HashResult.to_media_extract` and `core/app_service/scan_runner.py`'s post-hash EXIF backfill); each producer now writes one complete extract per file into the pipeline's `extracts` dict, so there is nothing left to merge. |
| `scanner/heif.py` | 95% | — | — | low: `tests/test_heif.py` opens files with a damaged item in a process of its own, for the scan and for the image service. Another defect of the HEIC library that ends the process would not be caught here; 120,000 random damages to the head of a phone photo found none. |
| `scanner/grey_store.py` | 87% | — | every scan writes through it (`TestGreySignatureSpill` in `tests/test_scan_pipeline.py`, plus the cancel path in `TestPipelineLateCancel`) | low-medium. The temporary-file lifecycle (lazy create, idempotent close and delete, index bounds, concurrent puts, and the in-memory form surviving pickle) is pinned by `tests/test_grey_store.py`. The I/O failure branches (a failed `put`, a failed or short `get`, a failed close or unlink) are not exercised. By design they degrade the affected files to "pixel check unavailable", and `scan_runner` logs the failure count after the hash and classify stages. |
| `scanner/hasher.py` | 80% | spot-add only | s06, s07, s11 (real fixtures, happy path) | uncovered tail (~20%) is rawpy / HEIC fallback paths only reachable with real raw files. Layer 3 covers the formats we ship fixtures for; spot-add a layer-2 test only if a real-world RAW format misbehaves. #822/#826 added `TestExifOrientationBeforeHashing` (EXIF-Orientation fixtures written with PIL — the rotated/upright pair hashes to distance 0), `TestRawSingleLibRawOpen` (the LibRaw **open count** and the preview's working resolution, observed against a fake rawpy handle because a real ProRAW DNG is 124–129 MB and ships in no fixture set), and `TestHashRecipeParity` (an Orientation-1 JPEG's phash/dhash/mean-color pinned to their pre-#822 hex, so any later recipe drift is loud). The RAW *decode* itself is still real-file-only. Recipe "5" adds the `phash_quality` ninth element, pinned by `TestPhashQuality` in `tests/test_hasher.py` (flat JPEG reads ~0, a block checkerboard reads above the 16.0 gate, undecodable and video return `None`, and both the fused and the split COMPUTE paths carry the value into `HashResult`). |
| `scanner/dedup.py` | 95% | — | s01, s07, s10, s11, s42, s65 | low — pure logic, well-covered. PR-4a: the burst (B5) and screenshot (B7) toggles are pinned by `tests/test_dedup_rule_toggles.py`. GROUPING 20: bursts, and the setting for the way a new list opens in, are pinned by `tests/test_burst_grouping.py`, from files on disk to **Keep best**; layer 3 is `qa/web/scenarios/s82_burst_grouping.py` (the Scan dialog choice, its reload, the way the new list opens in, and the Another shot chip). Internal `rows` and `path_to_hr` dicts are str-keyed (not `Path`-keyed) so genuinely-distinct files differing only by filename case (case-sensitive NTFS dirs; rare) survive — see #170. `TestCaseSensitiveCollision` pins this. Live Photo HEIC+MOV/MP4 pairs always share a group_id via pair edges fed into union-find — `TestLivePhotoPair` covers the unique-pair-forms-group case (#88 headline regression). `HashResult.to_media_extract()` (PR 2 of #187) is pinned by `TestHashResultToMediaExtract`; #786 extended it to layer in `HashResult.inmemory_signals` (JPEG's in-memory scoring signals) when present, pinned by `TestInMemoryJpegWiring` (both in `tests/test_scanner_exif.py`). #517 — the multi-hash confidence vote (`_dhash_confidence`: a pHash near-dup match is flagged `match_confidence="high"` only when an independent dHash also agrees; SHA-exact is always high) is pinned by `TestMatchConfidence`; the auto-select gate that drops `"low"`-confidence rows from the aggressive delete set lives in `core/services/auto_select.py::non_keepers_for_aggressive_delete` and is pinned by `TestNonKeepersForAggressiveDelete` in `tests/test_auto_select.py`. #526 — near-dup candidate search is one numpy XOR-popcount pass per record (`_near_dup_neighbors`); `TestNearDupNeighbors` pins it against a nested-loop reference (random, clustered, equal values, threshold boundary), and `TestNearDupGroups` covers the groups. `GROUPING_STRATEGY_VERSION` is a cache-keying token folded into the scan-worker fingerprint. #538 — `_classify_near_duplicates` decouples edge collection from classification so a genuine near-dup whose only bridge is already classified is no longer orphaned (true transitive closure); pinned at layer 1 by `TestUnderGroupingFix` (orphan-now-grouped + determinism under input shuffle) and at layer 3 by **`s65_passenger_bridge`** (#544 — three real burst frames form a both-pHash+dHash bridge that yields a 2-Ref-tier "passenger" group). #824 — the exact tier's two no-decision branches (RAW+lossy complementary, all-RAW) now emit `_complementary_edges` instead of returning nothing, so a RAW original and a *renamed* lossy export share a group_id while both stay `action=""`; pinned by `TestComplementaryGroupEdge`, which covers the headline pair, the all-RAW bucket, order-independence of the lex-min anchor, the unchanged all-lossy path, the #536 no-auto-delete guarantee, and both false-positive halves (mean-color #462 and dHash #524 still refuse the edge). No new layer-3 driver: the resulting group renders through the existing Ref + `N*%` passenger path that same-stem RAW+JPG pairs already exercise in s65. |
| `scanner/scoring.py` | 98% | — | s42 (scan + verify score pipeline end-to-end on a near-duplicate group) | very low — pure scorer for #187. Two-tier composite (Tier 1 format/derived penalties + Tier 2 eight weighted continuous signals); every dimension + Tier 1 + composite clamping + Live Photo MOV passenger rule + tie-break + `validate_weights` pinned by `tests/test_scoring.py` (75 cases). `apply_scoring_to_rows` (PR 4) and `ManifestRepository.rescore` (PR 4, lives in `infrastructure/`) are also pinned at layer 1 including the round-trip through SQLite. The 2 uncovered lines are defensive guards against malformed `group_rows` inputs that production callers never produce. |
| `scanner/autotune.py` | 100% | `tests/integration/test_autotune_ab.py` (GATE-2 no-regression A/B, `@pytest.mark.integration` skip-if; run locally) | `s66` + dev-rig manual checkpoint | Pure read-knee detection logic for the #551 in-pipeline ramp (`knee_from_throughput` over a `{concurrency: files/s}` map; `ReadKneeRamp` ladder state machine — acquire-time level tagging, fill-transient discard, files/s accounting, cached `knee` vs live `current_permits`). Covered at layer 1 by `tests/test_autotune.py`: knee curves (plateau→2, rising→cap, HDD→1, noisy-stable, flat-ties-small), fail-open (empty / single-rung / None / zero-rate / non-doubling gap), and the `ReadKneeRamp` state machine (ladder clamp, zero-byte skip, min-seconds gate, **completion-order invariance** (#551 F1), **fill-transient discard** (#551 F7), drained-level ignore, equal-timestamp no-divide-by-zero). No `# pragma: no cover` — the whole module is pure (no toolkit/Win32/I/O). The in-pipeline ramp wiring lands in #551 Phase 2 (`core/app_service/scan_runner.py`, real-I/O sampling hook behind `# pragma: no cover`); the determinism qa scenario `s66` (#551 Phase 3) drives the Scan-dialog autotune control and asserts autotune still yields the known-correct grouping (the real ramp only engages above the `_RAMP_MIN_SCAN_FILES` gate, so qa-sized fixtures fall open to static). #551 Phase 4 flipped the feature to **default-ON** (opt-out), raised the short-scan floor 256 → 1584 (the conservative N=8 bound on the first-scan sub-MAX read tax) and bumped `AUTOTUNE_RECIPE_VERSION` → "2" (clean cache invalidation). The flip is gated by reachable evidence rather than the unobtainable real mis-fit NAS: **GATE-1** (`tests/test_scan_pipeline.py::TestPipelineReadKneeRamp` — the REAL `ReadKneeRamp`, run through the gated reader pipeline with a synthetic in-flight latency cliff, detects the knee; two distinct cliffs so "always returns 2" can't pass) and **GATE-2** (`tests/integration/test_autotune_ab.py` — median-of-5 OFF-vs-warm-ON A/B asserting `median(ON) ≤ median(OFF) × 1.10`; observed ON/OFF ≈ 0.69 on the synthetic cliff). GATE-2 bounds the *algorithm's* overhead on an idealised cliff, not real SMB/wire contention — the actual NAS-knee≈2 / HDD-knee=1 measurement is the dev-rig manual checkpoint. The orphaned #577 `OccupancyProbe` shell + its `PHOTO_MANAGER_AUTOTUNE_PROBE` env-gated wiring were deleted in #579. |
| `scanner/walker.py` | 95% | — | s09 | very low — symlink + flat-mode branches well-covered. Junctions (#964): `TestJunctionsOnWindows` makes real ones and runs on Windows only (CI does); `TestJunctions` makes up what Windows says of real folders and runs everywhere. A real OneDrive folder, a real mounted volume and a junction in a folder that another PC shares are not in CI. `_has_win32_unsafe_name` flags trailing-`.`/whitespace names during the walk and emits a `loguru` warning once per unsafe path — see #169. #821 renamed `_is_in_skip_directory` → the public `has_skip_directory_ancestor` (now shared with `ManifestRepository.reconcile_skip_directory_rows`) and made it pure-string: `TestHasSkipDirectoryAncestor` (3 cases) pins backslash parsing, the ancestor-not-final-component rule, and the root bound; `TestWalkerSkipDirectories` gained the Synology `#recycle` case. |
| `scanner/media.py` | 95% | — | s06, s11 | very low — file-type detection covered for all listed formats. `is_video(path: str) → bool` (added V1 video-playback) is the canonical video-extension check, re-exported by `core/app_service/review_view.py`. `scanner/scoring._VIDEO_SUFFIXES` is a separate (narrower) set — consolidation is a tracked follow-up. |
| `scanner/similarity.py` | 98% | — | s52 (the number a real scan stores reaches the review API) | low — pure numeric logic on small pictures (`tests/test_similarity.py`): the CIEDE2000 colour difference is pinned to the published Sharma test pairs, the two colour constants to plain grey pictures checked against a formula written out in the test, the structure constant to one hand-built cell, the rest to properties of synthetic pictures (identical copy, re-toned copy, different picture, local change, crop, crop of another shape, shifted view, blank pictures, shapes too far apart, grey / palette / alpha / CMYK / 1-bit input). Not covered by a test: agreement with the full-size reference on real photos, which was measured once on 499 pairs of the two dev sets (same shown number on 391, within 2 on 485, largest gap 6) and is not re-run in CI. The pictures must be upright (EXIF-transposed) before a signature is made; a copy rotated in its pixels scores low. Two limits left as they are: a 16-bit grey picture is clipped by Pillow's conversion to RGB (the same conversion the hash pass uses), so two such pictures read as nearly white and score high; and for a picture 16:1 or wider the 8 px floor on the search plane leaves only the widest-fit placement, so a crop trimmed in both directions is not found. |
| `scanner/picture_digest.py` | 90% | — | s57 (a pair that differs only in metadata, and the same pair with one spot retouched) | medium: a false match deletes a photo. `tests/test_picture_digest.py` is mostly pairs that must NOT match: re-encoded, one changed pixel, orientation, colour profile, colour chunk, transparency, low bits of a 16-bit PNG or 10-bit HEIC, a second picture, a clip after the picture, RAW rendering tags, Lightroom edits and motion-photo settings in XMP, unknown tags and unknown data. Camera DNG and iPhone HEIC files are not in CI; on the owner's library every match was checked against a full decode (dedup-core research STATE, 2026-12-23). |
| `scanner/movie_digest.py` | 97% | — | — | medium: a false match deletes a video that plays something else. `tests/test_movie_digest.py` builds small files byte by byte: other dates, place and layout keep the fingerprint; one byte of the picture, rotation, trim, codec or an unknown part changes it; cut off, fragmented or damaged files have none. |
| `scanner/facts.py` | 95% | — | — | medium: a date or place it does not see can be lost with a file. `tests/test_facts.py` pairs what is lost with what only looks different (time zones, rounding, two spellings, an emptied place); `tests/test_picture_digest.py` and `tests/test_movie_digest.py` read them from whole files. A date or place under a name that does not say so is not reported. |
| `scanner/written.py` | 98% | — | — | medium: a rating or keyword it does not see can be lost with a file. `tests/test_written.py` holds each field against the same words in the others, and against files without them; the layouts were checked by hand against files from exiftool and ffmpeg, which CI does not have. A text under a name that says nothing about its kind, the XMP text of an MP4 outside its index (such a file then counts as another video), fields of camera makers, and names of clips, scenes and tracks are not read. |
| `scanner/repeats.py` | 100% | — | — | low: `tests/test_repeats.py` uses real overlapping folders, a junction and hard links; a share under two names is given as a made-up answer of the system. |
| `scanner/camera_moved.py` | 100% | — | — | low: a false match puts two pictures in one group for review, it marks nothing by itself. `tests/test_camera_moved_exact.py` checks every number against the plain way, to the last bit. `tests/test_dedup_camera_moved.py` holds one case for each limit (same light with other things, same things in another light). The limits were measured on two real libraries, see the comment at `_LIGHT_MIN`. GROUPING 22 (`tests/test_dedup_far_scene.py`): a half match, a spot on black, a bare wall and an almost black picture stay apart where the hashes say less, and on random libraries groups are only merged, no verdict moves and the order of the files does not matter. |
| `scanner/one_scene.py` | 100% | — | s82 | low: it decides which groups a burst or a moved camera joins, and marks nothing. `tests/test_one_scene.py` moves a camera along one long made-up scene, so what fits what is known: a walk is not one group, a shaking hand is, a short burst always is. The two limits were looked at on one real library, see the comment at `IN_ONE_BURST`. GROUPING 25 (`tests/test_frame_not_scene.py`): drawn slides on one screen, which fooled the scan, and the cases that must stay together (a moved camera, falling light, within a minute, no date, another time zone, a copy with a rewritten date, a burst of which one shot was taken again later). Residual: slides with little on them can still share a group. |
| `scanner/hash_search.py` | 100% | — | — | low: which pairs get a closer look, checked against a plain loop (`tests/test_dedup_far_scene.py`, `tests/test_dedup.py`). Not covered: the time in a library of hundreds of thousands of pictures; the number of pairs grows with the square. |
| `scanner/other_shot.py` | 100% | — | — | low: it only turns EXACT into REVIEW, after auto-select, so it marks nothing. `tests/test_other_shot.py` runs whole scans of written photos: another shot is similar and stays in its group, a copy with a rewritten, rounded or lost date stays EXACT, and a byte copy of a renamed shot gets no mark. Not covered: a camera that writes no part of the time below a second, whose other shots stay EXACT and unmarked. |
| `scanner/small_copy.py` | 99% | — | s57 (a smaller copy of a made-up receipt, and the same with one digit changed) | medium: the scan marks nothing for it, but Keep best and Enter mark a file with this hint, so a false match can cost a photo when the user does not look. `tests/test_small_copy.py` is mostly pictures that must NOT pass: one digit (also in pale small print beside a dark line), a mark at the very edge, brighter, more contrast, black and white, cropped, squeezed, mirrored, a coloured mark of the same brightness, a kept file that no camera took, damaged, tiny, transparent, animated, with a motion clip. Limits were set on real copies and checked on three other photo sets (dedup-core research STATE, 2026-12-24). |
| `scanner/two_shots.py` | 95% | — | s90 (two made-up pairs in a real scan) | low: it marks nothing; a false "two shots" leaves a copy on the disk without a question. `tests/test_two_shots.py` has mostly changed copies of one photo that must stay "cannot tell"; the limits were measured on real photos (`docs/audits/dedup-core-research-2026-11-05/progress/2026-12-27-two-shots.md`). |
| `core/app_service/two_shots_pass.py` | 95% | — | s90 | low: `tests/test_two_shots_pass.py` runs whole scans: cancel, out of time, an unreadable photo, a second scan that opens nothing. |
| `infrastructure/two_shots_facts.py` | 100% | — | s90 | low: without the kept answers a scan compares again (`tests/test_two_shots_pass.py`). |
| `core/app_service/cleaning.py` | 99% | — | s91 | medium: it deletes files. `tests/test_cleaning.py` moves real files to a folder that stands for the bin: which file is shown as the one that stays, a file that changed since the search, stop, a list or a drive that changed since the question, what the user says while it runs, clips, and a small bin that is too full or fills up meanwhile. `tests/test_cleaning_find.py` compares what the quick reading of a list finds with the whole records of 120 made-up lists that hold every special case, and the first answer with the complete one; it also holds that the first answer waits for no drive that sleeps, makes no whole record of a file and stays small, that a list is read at one moment, and that a disk that does not answer is told as one. How fast it is, no test says. Not covered: a real bin that is too full, the app killed in the middle, and a NAS switched off between the question and the clearing (the files then stay). |
| `core/app_service/bin_room.py` | 100% | — | s91 | medium: too much room told, and Windows may delete older files for good. The room is made up in `tests/test_cleaning.py`; a real bin of 20 MB was only tried by hand ([PR #1149](https://github.com/jackal998/photo-manager/pull/1149)). |
| `core/app_service/deleted_files.py` | 93% | — | — | medium: without it a deleted name is lost. `tests/test_deleted_files.py` reads the record as a later program would: a line before each file, a folder that cannot be written, a crash in the middle, a line that was cut off. Not covered: a disk that says it wrote and did not. |
| `infrastructure/copies_facts.py` | 92% | — | s91 | low: read back by every test in `tests/test_cleaning.py`. |
| `infrastructure/deleted_places.py`, `infrastructure/user_places.py` | 85% / 76% | — | s91 | medium: a drive told wrongly promises a bin that is not there. `tests/test_cleaning.py` has one case for each answer of Windows, and asks Windows about its own disk. |
| `core/app_service/small_copy_pass.py` | 100% | — | s57 | low: which pairs are compared is `reduced_copy_candidates` (`tests/test_auto_select.py`); this module reads them and writes the hint (`tests/test_scan_runner.py`). |
| `scanner/same_pixels.py` | 100% | — | s57 (a made-up receipt packed in another way, and the same with one digit changed) | low: only equal pixels pass, and the scan marks nothing for it; Keep best and Enter mark a file with this reason. `tests/test_same_pixels.py` is mostly pairs that must NOT pass: compressed again at three qualities (in both directions), one dot, another colour profile or colour space, another rotation, a 360 degree mark or Lightroom edits in one file only, cut off. |
| `core/app_service/same_pixels_pass.py` | 92% | — | s57 | low: `tests/test_same_pixels_pass.py` holds one case for each file that must not be asked about, and what is written down; `tests/test_scan_runner.py` runs it in a whole scan, with either file as the scan's original. |
| `scanner/thumbnail.py` | 93% | — | every scan of a still makes one (s52 reads the number taken from it) | low — the one thumbnail recipe (`tests/test_thumbnail.py`): long edge at the cap or within the draft undershoot, EXIF Orientation applied, no upscaling, in-place shrink, and a JPEG with a malformed EXIF block still gets a thumbnail. `draft_target` moved here from the image service and stays pinned by `tests/test_image_service.py`. The image service makes its pictures with the same functions; `tests/test_thumbnail_handover.py` checks that both give the same bytes for JPEG, PNG, WebP and HEIC. |
| `core/app_service/thumbnail_handover.py` | 100% | — | every scan with groups runs it | low — which thumbnails the review's cache gets (`tests/test_thumbnail_handover.py`): a real scan followed by the real `/api/image` route shows every grouped picture without decoding it, a picture edited after the scan is decoded again, a small RAW preview is left out, a failed write is counted and does not stop the scan. Not in CI: a scan through a mapped drive letter, whose paths resolve to the network form (checked by hand on real files: every grouped still was a cache hit). |
| `scanner/thumb_store.py` | 87% | — | every scan writes through it | low-medium, as `scanner/grey_store.py`: the temporary-file life cycle is pinned (`tests/test_thumb_store.py`: lazy creation, variable-length round trip, range and closed errors, deletion), the `OSError` branches of a failing disk are not. |
| `core/app_service/similarity_pass.py` | 97% | — | s52 | low — which rows get a number and against which Ref (`tests/test_similarity_pass.py`): the Ref is `pick_ref_winner`'s and is stored as 100, a same-bytes row is 100, a pixel-identical other file 99, a video and an ungrouped row none, a group whose Ref has no thumbnail none, cancel stops the pass; a look-alike group inside a burst is measured against its own Ref, and both ways of grouping show the number of their own Ref. Real-path check, not in CI: both dev sets rescanned, grouping and every verdict column unchanged, the row shown as Ref carries the stored 100 in every measured group. |
| `scanner/manifest.py` | 96% | — | every scenario writes a manifest | low. PR 1 of #187 added 4 columns (`exif_tag_count`, `gps_present`, `xmp_derived`, `score`) via the additive migration list. Old manifests auto-migrate on load; new columns default to NULL or 0. #651 — `write_manifest(keepers=…, non_keepers_for_delete=…)` folds the post-scan auto-select KEEP-stamp/decision writes onto the same tmp connection before the single `os.replace`, so the manifest is atomic *including* auto-select — no rows-without-decision incoherence window. PR-3 — the fold no longer locks the keeper (`build_auto_select_writes(..., lock_keepers=False)`). `TestAutoSelectPipeline` (`tests/test_scan_runner.py`) pins one-read coherence, fresh-scan rollback (injected mid-write failure → no partial manifest), and re-scan clobber (a failed re-scan leaves the prior manifest byte-identical). `keepers=None` (auto-select off) is the byte-identical pre-#651 path. The schema-migration ALTERs are shared with `ManifestRepository.ensure_schema` via `migrate_manifest_schema(conn)`. #820 added 2 nullable TEXT columns (`subsec_time_original`, `offset_time_original`) the same additive way, with the `_DDL` / `_INSERT` / `ManifestRow` companion edits; `test_subsec_and_offset_written_to_new_manifest` pins that a fresh manifest carries them from its own DDL and that the burst case (same `shot_date`, different sub-second) round-trips. #517 — `match_confidence` is inserted from `ManifestRow` and pinned by `test_match_confidence_written_to_new_manifest` (a `"low"` row stores `low`, a plain row stores NULL). Recipe "5" adds `phash_quality REAL` the same way: `test_phash_quality_written_to_new_manifest` pins that a scored row round-trips 16.4 and an unscored (video) row reads NULL. WP-D: the scan writer carries the `decision_log` table forward on a rescan and logs the auto-select writes, pinned by `tests/test_decision_log.py::TestScanAutoSelect` and `TestRescan`. |
| `scanner/byte_budget.py` | 94% | — | covered via the scan pipeline | Pure byte-budget gate for the #587 HASH-stage OOM fix (count alone — `hash_in_q`+`compute_inflight`=257 buffers × up to ~130 MB DNG ≈ OOM — cannot bound RAM; this caps in-flight *bytes*). The byte cost is acquired in the READER worker (`scan_runner._gated_read` / `_budgeted_read`) so the reader pool back-pressures, and released in the compute done-callback. Layer 1 by `tests/test_byte_budget.py`: accounting, admit-one-over-budget (a single file larger than the whole budget can't deadlock), **cancel-wake** (a thread blocked in `acquire()` must wake on cancel — the #492/#495/#507/#561 deadlock scar class), zero-byte no-op, release clamp/never-raise, the concurrent peak-`_inflight ≤ budget` invariant, and `default_budget_bytes` clamp (floor 256 MiB / cap 2 GiB / probe-fail fallback). The real-OS RAM probe (`_probe_total_ram_windows`/`_posix`) is `# pragma: no cover` (can't run portably on CI; exercised by monkeypatch + local runs). The pipeline WIRING is pinned by `tests/test_scan_pipeline.py::TestByteBudgetPipelineBound` — it drives the real thread-branch with compute held closed and asserts the reader pool is back-pressured by the budget (the pre-#587 version reads the whole library into RAM and fails it). |

### `core/`

| Module | Layer 1 | Notes |
|---|---|---|
| `core/models.py` | 100% | dataclasses |
| `core/services/sort_service.py` | 100% | pure logic |
| `core/services/interfaces.py` | 100% | dataclasses + protocols |
| `core/services/auto_select_rules.py` | 96% | PR-4a — the named rule toggles (B3, B4, B5, B6, B7, B8) with their defaults, the strict-boolean resolver and the write-side validator. Pinned by `tests/test_auto_select_rules.py`. Layer 3: s81 (WEB-ONLY, live run pending the owner's OK). |
| `core/services/live_photo.py` | 100% | PR-4b — pairs each Live video with its qualifying stills (same group, folder and ContentIdentifier; file names are not read). Pinned by `tests/test_live_photo_pairs.py`, and the B6 follower rule by `tests/test_auto_select.py::TestLiveVideoRule`. Layer 3: none (no sandbox fixture carries a ContentIdentifier). |
| `core/services/auto_select.py` | 96% | pure helper for #212. PR-4a: the delete blocker chain and `rule_trace` are pinned by `tests/test_auto_select.py::TestRuleToggles`. Picks the top-scored row per duplicate group; consumed by `core.app_service.scan_runner.run_pipeline` when the scan dialog's "Auto select after scan" checkbox is on; the question whether a copy is proven (`doubt_unproven_copies`) is asked after every scan, pinned by `tests/test_written.py::test_keep_best_offers_no_file_that_holds_a_text_of_its_own`. Tie-break + None-handling mirror `select_paths_top_n` (`core/app_service/action_resolve.py`) so manual and auto runs converge on the same keeper. Layer 3: s49 covers the full pipeline including #239's visual-selection step — the client selects the `action="KEEP"` rows in the result tree once the post-scan manifest loads. PR-3 (#1047) — `plan_auto_select`, `row_confidence_level`, `below_threshold`, `groups_needing_look` and `resolve_confirm_below` implement the confirm threshold (`high` default, `medium`); `non_keepers_for_aggressive_delete` takes `confirm_below` and excludes below-threshold rows. Pinned by `TestConfidenceThreshold` in `tests/test_auto_select.py` (including the #1047 case, `test_review_high_not_delete_eligible_when_threshold_high`); layer 3 is s49/s57 (medium) and s80 (high). #824 — `non_keepers_for_aggressive_delete` gained `_raw_displaced_keepers`: when a group's keeper is a RAW (extension-typed, `RAW_EXTENSIONS` + `.tif`/`.tiff` to match `get_file_type`), the best non-RAW row is protected alongside it, so the new exact-tier complementary edge cannot demote a JPEG export into the delete set. It guards BOTH consumers at once — the scan-time aggressive path and `best_copy_plan` (what **Keep best** does, #744), which shares the helper. Pinned by four cases in `TestNonKeepersForAggressiveDelete` (spared-displaced-keeper, still-deletes-a-lower-ranked-duplicate, all-lossy unaffected, `.tiff` counts as RAW) plus two end-to-end regressions in `tests/test_dedup.py::TestComplementaryGroupEdge` that drive classify → score → both consumers. |
| `core/constants.py` | 100% | Toolkit-free home for `IGNORE_DECISION` (web-port PR 4a), so the drift tests (`test_web_qt_free.py`, `test_review_service.py`) import it without dragging in a UI layer. The desktop-only view-role constants that used to live alongside it went with the client in #646. |

### `core/app_service/`

| Module | Layer 1 | Notes |
|---|---|---|
| `core/app_service/scan_runner.py` | 84% (full suite) | Toolkit-free scan pipeline (extracted in web-port PR-B). `run_pipeline(config, cancel_token, bus)` is the single entry point. All module-level helpers (`_time_hash_executor`, `_profile_process_pool`, `_stratified_sample`, `_valid_hash_pool_rates`, `hash_pool_fingerprint`, `store_hash_pool_rates`, `_assign_process_pool_to_kill_job`, `_StageTracker`, `_calibrate_hash_pool`) live here as the single source of truth; The `TestHashPoolCalibration` tests in `test_scan_pipeline.py` import from `core.app_service.scan_runner` and call the live functions directly — these are the load-bearing calibration tests (fresh-vs-cached rates, old cache entries with grouping keys, version-token cache invalidation, #609 multi-device+NAS shortcut). Happy-path and pre-cancel tests in `tests/test_scan_runner.py`. `tests/test_scan_runner.py::test_importing_scan_runner_does_not_import_pyside6` pins the no-UI-toolkit seam in a subprocess. Uncovered ~16%: the pipeline's HASH+EXIF+CLASSIFY+SCORE+WRITE stages run in all scan-worker tests but coverage is distributed across the full suite; targeted at just `test_scan_runner.py` alone it's lower because those tests drive only the happy-path + cancel. #651 — the post-scan auto-select pass (keeper locks + optional aggressive-delete decisions) is now handed to `write_manifest(keepers=…, non_keepers_for_delete=…)` instead of a separate post-write auto-select call (removed in A5), so keeper locks land atomically with the manifest; pinned by `TestAutoSelectPipeline` (atomicity + rollback + re-scan clobber). #786 — `_route_outcome` now checks `HashResult.inmemory_signals` (set only for JPEG) and, when present, writes the extract straight into `extracts` instead of queueing to `exif_queue` — JPEG never touches the exiftool subprocess. `TestPostHashCancelKillsExif` (`test_scan_pipeline.py`) was updated to use fake `.mov` files instead of JPEGs so its exiftool-wedge scenario still exercises the queued path. |
| `core/app_service/events.py` | **omit** | `ScanProgressBus` is a `runtime_checkable` Protocol — its stub method bodies (`...`) cannot be invoked from unit tests. Covered by the real `SseScanBus` in `app/web/routes/scan.py` and by `_SpyBus` in `tests/test_scan_pipeline.py`. |
| `core/app_service/dtos.py` | 100% | plain `@dataclass` — every field exercised by the construction in `test_scan_runner.py` and `TestHashPoolCalibration._make_config`. |
| `core/app_service/cancel_token.py` | 100% | pinned by `tests/test_cancel_token.py`; also exercised by every cancel test in `test_scan_pipeline.py` via `worker._cancel_token`. |
| `core/app_service/execute_service.py` | 84% (full suite) | Headless execute/remove/prune/save backing the Phase 2C1 `POST /api/{execute,remove,prune,save}` routes (`app/web/routes/execute.py`, 77%). Stateless (own `ManifestRepository` per call); reuses `DeleteService` (send2trash), `write_delete_log` (audit CSV), `ManifestTxn.transition` / `record_deleted`. D7 per-file outcome write keeps the DB crash-consistent. **Every deleted/ignored `source_path` is re-validated against `allowed_roots` via `path_safety.is_under_roots` before any filesystem op** — the 2C1 adversarial-review ship-blocker fix: an in-root manifest carrying an out-of-root `source_path` row can no longer delete that file. Pinned by `tests/test_web_execute_service.py` + `tests/test_web_execute_routes.py` (out-of-root refusal regression, locked-gate 409, concurrency mutex 409 via a real two-request race, per-file consistency on a mid-batch missing file, save in-place + save-as copy). **#686 prune additions:** `prune_singletons` gained an explicit-`paths` mode (`TestPruneSingletons` — prunes only the named singletons, ignores `include_actioned`, skips locked, drops non-singletons), the web analog of Qt's `_apply_singleton_prune(to_prune)`; `classify_singletons` (`TestClassifySingletons`) + `POST /api/prune/candidates` (`TestPostPruneCandidates`) return the `{plain, actioned, locked}` buckets the web prune flow offers from — needed because the review view drops single-member groups, so the FE can't classify singletons itself. Cross-cutting CSRF / manifest-root trust-boundary hardening is tracked in #662 (out of 2C1 scope — also spans the 2B1 `PATCH` routes). |
| `core/app_service/live_clips.py` | 100% | Which clips a Set Action to Keep or Skip frees, which ones one to Delete leaves with their photos, and which clips Execute leaves because a photo of them stays (`R-REVIEW-7`). For Execute, one test holds the photo open so that Windows refuses the real delete, and 120 random lists with random failures, folders that are away, and skipped and kept copies are executed several times and check that no photo is left without its clip and that every file left behind is named. `tests/test_live_clips.py`, on real list files, also covers the server side of **Skip now** and its Undo: the clip is freed in the same write, a locked one is refused by name with nothing written, and a clip whose photo was skipped says so. A clip that is freed by mistake stays on the disk. |
| `core/app_service/path_safety.py` | 82% | Pure headless `is_under_roots(path, allowed_roots)` predicate (resolve both sides, `relative_to`, `False` on empty/malformed/escape). Single source of truth shared by `app/web/routes/_path_guard.validate_under_roots` (the HTTP 400/403 wrapper) and `execute_service`'s per-row delete guard, so the route-envelope check and the per-file delete check can't diverge. `files_under_roots(paths, roots)` is the form for bulk marks: it compares names first and asks the disk once per folder that does not match (`tests/test_path_safety.py`). Exercised by the execute route/service tests + the existing `_path_guard` 403 parametrized suite. The list file is judged apart (`_path_guard.validate_manifest`): any folder once opened, pinned by `tests/test_web_execute_routes.py::TestListStoredAwayFromItsPhotos`. |
| `core/app_service/action_resolve.py` | ~95% (full suite) | Toolkit-free pattern dispatcher — the single home for the Set-Action-by-Field matching rules. Public API: `resolve_matched_paths(groups, field, pattern) -> list[str]` — dispatches empty-pattern guard, `__cmp__:op:value`, `__top_n__:n:order`, and plain case-insensitive regex (`re.error` propagates). Encode/decode helpers (`encode_cmp_pattern`, `encode_top_n_pattern`, `decode_cmp_pattern`, `decode_top_n_pattern`) also exported. Layer-1 coverage in `tests/test_action_resolve.py` (`TestThresholdSelectionLogic`, `TestTopNSelectionLogic`, `TestPatternEncoding`, plus the `TestResolveMatchedPaths` dispatcher). Consumed by `action_service.bulk_decide`. |
| `core/app_service/action_service.py` | ~90% (full suite) | Headless bulk-decide service backing `POST /api/action/bulk-decide`. `bulk_decide(manifest_path, field, pattern, action, *, allowed_roots, confirmed_locked, preview) -> dict`. Loads `MainVM` directly (raw `PhotoGroup`/`PhotoRecord` objects) so `resolve_matched_paths` can filter on live attributes. **Every resolved `source_path` is re-validated against `allowed_roots` via `files_under_roots` before any DB write** — the 2C1 adversarial-review ship-blocker fix: an in-root manifest carrying out-of-root rows cannot mutate those records. Locked-row gate (`ValueError(("locked_paths", [...]))`) fires for decision actions when a matched locked row is not named in `confirmed_locked` and matched rows have `is_locked=True` (reads `is_locked` from the already-loaded VM objects, never from the client). Preview path returns the affected set without any write and without the list. After a write only decisions and locks are read again; the answer holds only the mark and lock of the files that changed (`changed`) when the list the window shows is the one in the manifest (`shown_state`), else the whole list, and the list a window makes of it equals a full load (`tests/test_action_answer.py`). Pinned by `tests/test_web_action_routes.py` (plain-regex, `__cmp__`, `__top_n__`, preview, empty-pattern, `__lock__`, out-of-root filter, locked 409, confirmed_locked 200, a row locked after the 409 gets a second 409). |
| `core/app_service/group_decision.py` | 100% | Saves the user's decision for one whole group (`POST /api/action/decide-group`): marks, locks and the `group_handled` mark in one transaction, without loading the list. Pinned by `tests/test_group_decision.py` through the route on real SQLite files: a group that changed since, unconfirmed locks, Undo through `PATCH /api/decision`, and Keep best on the groups with special rules (RAW, burst, no score). Layer 3: s72, s75, s83. |
| `core/services/group_question.py` | 100% | What is still open in a group, and whether it holds photos of different moments (`R-REVIEW-10`). Pinned by `tests/test_group_question.py` through `serialize_groups`, mostly with groups that must go on asking. | low: it hides nothing and marks nothing; a wrong answer moves a group from one switch to another. |
| `app/web/routes/action.py` | ~90% (full suite) | `POST /api/action/bulk-decide` route. Validates manifest path against `allowed_roots` (403), checks manifest on disk (404), runs `bulk_decide` in `run_in_executor`. Error map: `re.error` → 400 `invalid_pattern`; `ValueError(("locked_paths",...))` → 409; other `ValueError` → 422; `FileNotFoundError` → 404. Returns `BulkDecideResult`. Pinned by `tests/test_web_action_routes.py`. |
| `core/app_service/settings_migration.py` | 100% | Toolkit-free #258 legacy-settings migration (extracted in web-port PR 4a). `resolve_source_entries(settings)` returns the canonical `sources.list` shape, falling back to the legacy `sources.{iphone,takeout,jdrive}` keys so an upgrader carrying only the legacy keys doesn't silently lose their source list. Consumed by the web settings loader (`app/web/routes/settings.py` resolves it on GET, closing the same gap on the web side). Pinned by `tests/test_settings_migration.py`. |

### `infrastructure/`

| Module | Layer 1 | Layer 2 | Layer 3 | Residual risk |
|---|---|---|---|---|
| `infrastructure/manifest_repository.py` | 98% | — | every scenario, s42 | very low. `is_locked` column persistence (#164) is round-tripped in `TestIsLockedPersistence` (4 cases): default-False on load, additive migration on pre-#164 DBs, ``batch_update_lock_state`` write+read, and unlock-after-lock. PR 1 of #187 added 4 scoring columns via the same additive migration pattern; round-trip pinned by `TestScoringSchemaMigration` (3 cases) and the score-loads-into-PhotoRecord tests. PR 4's `rescore(weights)` is pinned by `TestManifestRepositoryRescore` (5 cases) — including weight validation, custom-weights flipping the winner, and `NULL` preservation for Live Photo MOV passengers. #584 added the `outcome` column: the unguarded `ManifestRepository.finalize_outcome` and its `TestFinalizeOutcome` cases were deleted in A5; the outcome write is now pinned by `tests/test_outcome_chokepoint.py` (`ManifestTxn.record_deleted`, `transition`). Visibility predicate changed from `executed=0` + Python filter to `WHERE outcome=''`; `TestLoadOutcomeVisibility` (renamed from `TestRemoveFromReview` in A5; the ignored-outcome write is pinned by `tests/test_web_execute_service.py::TestRemoveFromReview`) uses `_DDL_WITH_OUTCOME` for pre-seeded rows. #820 appended `subsec_time_original` / `offset_time_original`, pinned by `TestSubsecTimeOriginalMigration` (4 cases) against a `_DDL_PRE_820` fixture that reproduces the exact schema on users' disks today: columns added, pre-existing rows read back NULL with every other stored value intact, a leading-zero value round-trips, and — the case a naive migration gets wrong — the columns **survive the #433 `dest_path` copy-table rebuild**, which recreates the table from a hardcoded DDL and would silently drop any column missing from `_POST_DROP_COLUMNS`. Neither column is in `_LOAD_ALL_SQL` or `rescore()`'s SELECT: no UI column and no scoring weight reads them yet, so adding them there would be dead code. Recipe "5"'s `phash_quality` is pinned by `TestPhashQualityMigration` (column added to a pre-existing manifest, pre-"5" rows read NULL, a value round-trips, and the value survives the #433 copy-table rebuild). #821 added `reconcile_skip_directory_rows` (dismisses pre-#482 recycle-bin / system-folder rows when a manifest is opened) — pinned in its own file `tests/test_manifest_skip_reconcile.py` (8 cases: the stale row leaves the review set and persists `outcome='ignored'`; Synology `#recycle`; the false-positive guard for lookalike folder/file names; the missing-file row still loads unchanged; idempotence; `deleted` never re-opened as `ignored`; a READ-ONLY manifest still opens with a WARNING and its rows live — the reconcile is fail-soft because it is housekeeping inside someone else's `load()`; and a row finalised `deleted` in the window between the candidate SELECT and the dismissal UPDATE keeps `deleted`/`executed=1`, which is why the write is guarded with `AND outcome=''` and keyed on `id`). Kept out of `test_manifest_repository.py` so the reconcile's fixture manifests — built through the production `write_manifest` path, i.e. WITHOUT the `outcome` column — stay next to the tests that depend on that shape. #680 added `exif_tag_count` / `gps_present` / `xmp_derived` to `_LOAD_ALL_SQL` and threaded them onto `PhotoRecord` (they were stored since #187 but never read back), so `GET /api/manifest` can serialise the per-dimension scoring signals. Pinned by `test_scoring_signals_load_from_db_into_photo_record` (both a signal-bearing and a signal-free row, so a row cannot inherit its neighbour's values) and `test_exif_tag_count_null_survives_load`. That NULL case is the load-bearing one: `PhotoRecord` defaults these to `None`/`False`, which are also legitimate readings, so a column silently dropped from the SELECT reads as "no GPS, no XMP, census never ran" on every row with nothing raising. Layer 3: the **web** s42 driver (`qa/web/scenarios/s42_scoring.py`) now asserts the three values through the API, reaching the desktop driver's assertion scope without a SQLite backdoor. #517 — `match_confidence` is an additive nullable column that is in `_LOAD_ALL_SQL`, `_POST_DROP_COLUMNS` and the rebuilt DDL, pinned by `TestMatchConfidenceMigration` (column added to a pre-confidence manifest, old rows load as `None`, a stored `"low"` survives the #433 rebuild, and `load()` lands it on `PhotoRecord.match_confidence`). |
| `infrastructure/list_file.py` | `tests/test_list_in_use.py` (real SQLite: reads and writes wait while another connection holds the whole file for 6 s, as on a slow network drive; a copy gives up on a list that stays held and leaves no file; an Execute waits for such a list once), `tests/test_cleaning.py` (the simple cleanup too) | — | every scenario | low. No test runs on a network drive. That nothing opens a list beside it: `test_probe_a_list_file_is_opened_in_one_place`. |
| `infrastructure/decision_log.py` | `tests/test_decision_log.py` (real SQLite, no mocks) | — | — | low. Append-only decision log (WP-D, R-LOG-1): the snapshot → guarded UPDATE → diff-append bracket that every manifest write runs inside its own transaction, plus the carry-forward read and the read API. Each verb and source has a pinned test; the append-only triggers are pinned by `TestSchema`. |
| `infrastructure/list_settings.py`, `scanner/look_alikes.py` | `tests/test_grouping_way.py` (real SQLite, through the app) | — | none yet: the app has no control for the way of grouping | low. An unknown or missing value reads as the way every list had before. |
| `infrastructure/settings.py` | 100% | — | every scenario | none |
| `infrastructure/i18n.py` | 93% | — | s22 (live language switch — the UI re-renders in place, locale persisted in settings.json) | low — uncovered branches are defensive `except (OSError, yaml.YAMLError)` paths in `available_locales()` and a couple of guards. The `test_zh_tw_has_every_key_present_in_english` test pins parity between the en and zh_TW catalogs at PR time, so a missing translation never ships silently. |
| `infrastructure/delete_service.py` | 93% | spot-add only | s13 (planned per #80) covers happy-path real send2trash | recycle-bin behavior on networked drives untested; error paths exercised via mocks. Spot-add a layer-2 test for specific bug cases (locked file, network drive, permission denied). |
| `infrastructure/utils.py` | 89% | spot-add only | s08 (real EXIF on real fixtures) | DNG fallback only mocked. If a real DNG ever returns metadata in a shape we don't anticipate, that's the moment to add a layer-2 spot-test pinning the parse. |
| `infrastructure/image_service.py` | **omit** | depends on running `QApplication` for image decode | s01, s05 | full responsibility on layer 3. Still carries a real layer-1 suite (`tests/test_image_service.py`) for the pure pieces — byte-budget LRU, cache-key derivation, and (#622 Phase 2) the 5 s per-path source-mtime stat TTL in `_MtimeStatCache`, whose clock, stat function and entry cap are injected so both the TTL and the eviction are tested without sleeping, without patching stdlib, and without allocating the production cap. The bound is covered from both sides — 10k distinct paths with the clock advanced past the TTL, and a 500-path burst inside one TTL where the expiry sweep finds nothing and oldest-first eviction has to carry it alone. The module-global `_mtime_cache` is reset by an autouse fixture in `tests/conftest.py`; without that reset one test's `tmp_path` stat would still be cached when the next test reuses the path inside 5 s. |
| `infrastructure/device_key.py` | 90% (#622 Phase 2) | — | s01, s05 (preview click path); every scan scenario via the HASH stage | very low — `device_key` + `is_remote_drive` extracted verbatim from `scanner/workers.py` so the preview coordinator and the scanner's HASH stage bucket by ONE definition (a second implementation would let the two disagree about how many concurrent reads a NAS may take, invisibly to every other test). `tests/test_device_key.py` holds the tests that moved with it, plus `TestDeviceKeyReexport`, which pins that `scanner.workers` re-exports the same objects AND that patching the defining module still reaches callers through the re-export — the monkeypatch seam every platform-independence test in that file depends on. The only uncovered lines are the `# pragma: no cover` Win32 `WNetGetConnectionW` / `GetDriveTypeW` boundaries, which cannot run on Linux CI. |
| `infrastructure/housekeeping.py` | `tests/test_housekeeping.py` (≥70%) | Unused, surplus and half-written cache files go; other files in a user-chosen folder stay; old deletion lines are moved before a log goes; a real app start; a killed scan leaves no temporary file (Windows only) | — | the 2 GB limit is applied to thumbnails only at start |
| `infrastructure/transcode_service.py` | `tests/test_transcode_service.py` (≥70%) | CI-safe: cache-key determinism, mtime-sensitivity, cache-hit short-circuit (no ffmpeg), per-key lock, atomic rename naming, and (#854) binary resolution — the shipped `_internal/ffmpeg/` sub-directory, a user's replacement set in `<exe dir>/ffmpeg/`, the loose legacy locations, PATH, and nothing — plus H.264 encoder selection from a faked `ffmpeg -encoders` listing (the bundled LGPL build has no libx264). The packaged layout itself (PyInstaller placement, the bundled binaries running, the real `/api/media?transcode=h264` round-trip) is verified by a local release build, not by layer 1 — see the #854 entry in `docs/features.md`. Real ffmpeg encode is gated by `tests/integration/test_transcode_integration.py` (runs in `bench-sanity` CI job via `apt-get install ffmpeg`). Residual risk: concurrent Semaphore(2) deadlock on exception is unit-tested; real NAS latency / disk-full / corrupted ffmpeg output are dev-rig verifiable only. |
| `infrastructure/logging.py` | **omit** | module-level loguru sink setup; no executable surface | — | none — touched implicitly when other tests import. Since #948 the autouse `_isolate_delete_log_dir` fixture in `tests/conftest.py` redirects `get_delete_log_directory()` to a per-test pytest temp dir, so no test writes an audit CSV into the user's real `%LOCALAPPDATA%\PhotoManager\delete_logs`; `TestExecuteAuditCsvIsolation` in `tests/test_web_execute_service.py` fails if that redirect goes inert. Since #968 the autouse `_isolate_app_data_root` fixture sets `PHOTO_MANAGER_DATA_DIR` (resolved in `infrastructure/app_data.py`) to a session temp dir, which every default app-data path honours (thumbs, transcodes, logs, delete logs); `tests/test_app_data_isolation.py` fails if the thumb cache or logs ignore it. `python -m qa.web.serve` (the documented local QA server) and `qa/web/smoke_test.py` without `--url` (in-process server) set the same override via `ensure_isolated_app_data()`. The owner's own launches, `python -m app.web.main` and `launcher.py`, do not set it and keep using the real app-data folder. CI's `web-scenario-batch` job starts `app.web.main` on an ephemeral runner, so it is not affected. |

### `app/web/`

The web API modules are excluded from the main `[tool.coverage.run] source` list
in `pyproject.toml` (they live under `app/` which IS in source, but the lifespan
and `__main__` blocks are marked `# pragma: no cover`).

| Module | Layer 1 | Notes |
|---|---|---|
| `app/web/main.py` | `tests/web/test_static_mount.py` (SPA mount contract) | The SPA static-mount branch (`frontend_dist` param, `dist.exists()` guard, `StaticFiles` mount) is covered by `TestStaticMountPresent` and `TestStaticMountAbsent` in `tests/web/test_static_mount.py`. The `_lifespan` context manager and `__main__` block are `# pragma: no cover` (require a live server; covered by the `web-dom-probe` CI job and local runs). The `create_app()` factory shape itself is the contract being tested. |
| `launcher.py` (repo root) | `tests/test_launcher.py` (97%) | The desktop entry point — uvicorn boot plus the pywebview window; `PHOTO_MANAGER_WEB_SMOKE` selects the headless boot-and-exit path `release.yml` uses. **Not** coverage-omitted: it IS measured at layer 1. Layer 1 covers the real decision + contract logic — the WebView2-runtime loud-fail (a silent-blank-window failure mode; the `winreg` `pv`-probe for present / absent / `0.0.0.0`-placeholder), the single-worker/daemon/factory uvicorn boot contract, health-gated startup, and the loopback-only (never `0.0.0.0`) window URL + graceful-shutdown-on-close. `webview.create_window`/`start` and the real uvicorn thread are injected/mocked so no window opens in CI. **Residual risk:** the actual native WebView2 window + real HEVC playback is a **manual Windows smoke** (`python launcher.py`), the same manual-checkpoint shape as the release-build smoke. |
| `app/web/routes/i18n.py` | `tests/test_web_i18n.py` (93%) + `tests/test_web_i18n_callsite_keys.py` (static probe) | `GET /api/i18n/{locale}` returns `{locale, strings, available}`; `strings` is filtered to the **`web.*` namespace only** (the few keys that the server reads itself are never served). Catalog + available-locales are `lru_cache`-d (static files). 404 for unknown locales; the translations-dir-missing 500 branch is defensive dead-code (the one uncovered line). `test_web_i18n_callsite_keys.py` is a static probe asserting every `t('web.…')` call-site key in `frontend/src` exists in `en.yml` (a typo'd key would otherwise render English forever with no signal), and the reverse: every key of `en.yml` is read somewhere, whole or put together from parts (a text that nothing shows would otherwise be translated and reviewed for nobody). It does not catch a dead key below a prefix that the code completes (`web.decide.${key}`) when the rest of the key is a word that stands anywhere else in the code. Layer-3: `qa/web/scenarios/s22_language_switch.py` and `s58_language_switch_preserves_manifest.py` exercise the full client-side locale-switch flow (toggle click → PATCH /api/settings → GET /api/i18n/zh_TW → re-render). Frontend store logic (`initI18n`/`setLocale` persist+refetch) is unit-covered in `frontend/src/i18n/useI18nStore.test.ts`. |
| `app/web/routes/settings.py` | `tests/test_web_settings.py` (if present; see Notes) | `GET /api/settings` returns only the `_WEB_SETTINGS_KEYS` allowlist (prevents future sensitive-key leaks). `PATCH /api/settings` validates all keys before any write (validate-all-then-apply), rejects unknown keys with 400. `PHOTO_MANAGER_HOME` env override controls the settings.json path — see Settings isolation note in the web scenario layer section below. Layer-3: s22 and s58 call `PATCH /api/settings ui.locale` in their restore steps; the round-trip is exercised implicitly. |
| `app/web/routes/media.py` | `tests/test_web_media_route.py` (≥70%) | `GET /api/media` — raw-byte streaming endpoint with HTTP Range/206 support for video (and generic media) files. V1: direct file streaming (path guard, 400/403/404/416). V2: `transcode=h264` query param routes the SOURCE through `TranscodeService.get_transcoded_path` (run_in_executor, cached H.264) then serves the cached file via the same `_serve_file` helper — no Range logic duplicated. `TranscodeUnavailable` → 501; `TranscodeError` → 500. Layer-1 covers all V1 Range branches + V2 transcode-hit with pre-placed cache (no ffmpeg), 501 when ffmpeg absent, path-guard still active on the source for transcode requests. Layer-2 integration (`tests/integration/test_transcode_integration.py`, ffmpeg-gated): real HEVC→H.264 output, ffprobe confirms codec_name==h264, faststart atom order. Layer-3: `s69_video_playback.py` (VP9 decode + playback) + `s70_video_transcode_fallback.py` (synthetic error → swap-once, codec-independent) + `s71_grid_video_tiles.py` (group-grid: per-tile decode + GMC group-play broadcast + master-scrub convergence). |
| `frontend/src/components/GroupGrid.tsx` | Layer 3: `qa/web/scenarios/s71_grid_video_tiles.py` — grid renders with N tiles for a 2-member video group, `grid-container` testid visible after group-row click. No layer-1 unit tests (React component assembly; the testable pure-logic helpers are in `frontend/src/lib/groupMediaSync.ts`). |
| `frontend/src/lib/videoStill.ts`, `frontend/src/hooks/useStill.ts`, `frontend/src/components/StillImage.tsx`, `frontend/src/lib/endLoad.ts` | The small picture of a file, and the first frame of a video that the server has none of. `frontend/src/lib/videoStill.test.ts` — two at a time, the last asked first, none that has left the page, once for each video. `frontend/src/lib/decide/pictures.test.ts` and `frontend/src/components/simple/Pictures.test.tsx` — where it is used, the small picture before the large one, reading ahead. A real video is only read in s71. That a request really ends when a large picture leaves the page was seen by hand in Chromium. |
| `frontend/src/components/VideoTile.tsx` | Layer 1: `frontend/src/components/VideoTile.test.tsx` (vitest/jsdom) — no `<video>` before click (click-to-mount, no eager decode); after click a `<video>` with the `{testId}-video` data-testid mounts and registers with the provider on mount + unregisters on unmount. Layer 3: `qa/web/scenarios/s71_grid_video_tiles.py` — click mounts `<video>`, readyState >= 2, currentTime > 0. Probe: `tests/test_web_dom_probes.py::test_probe_video_tile_video_element_carries_video_testid` pins the `-video` data-testid so s71's locator can't silently drift. Per-tile transcode-fallback state is the `[useTranscode, videoFailed, canPlay]` triple from `PreviewPane.tsx`, replicated per tile (hooks rules require a child component per tile). |
| `frontend/src/components/GroupMediaController.tsx` | Layer 1: `frontend/src/components/GroupMediaController.test.tsx` (vitest/jsdom) — out-of-order `durationchange` keeps the slider max at the MAX; master shrinks to the surviving max when the longest player detaches; the threshold autoplay guard calls `playAll` EXACTLY ONCE at `expectedPlayerCount` and not again on churn; listeners detach on unregister and on controller unmount. Layer 3: `qa/web/scenarios/s71_grid_video_tiles.py` — group pause/play broadcast reaches both MOUNTED tiles; `gmc-progress-slider` real pointer drag seeks all tiles to within 1.5 s of the read-back target (seek commits on release). Pure helper logic covered by `frontend/src/lib/groupMediaSync.test.ts`. |
| `frontend/src/lib/groupMediaSync.ts` | `frontend/src/lib/groupMediaSync.test.ts` — unit tests for all 6 pure helpers: `isMajorityPlaying`, `shouldUpdateMasterDuration`, `shouldTrackPlayerPosition`, `computeMasterPosition`, `computeMuteTargetVolume`, `volumeIconForValue` / `playButtonIconForState`. These helpers are the load-bearing ported-from-Qt logic; covering them at layer 1 prevents silent drift from the Qt reference. |
| `frontend/src/lib/rowMetrics.ts` | `frontend/src/lib/rowMetrics.test.ts` — the two density value sets and `estimateRowSize`'s four answers (72 / 78 / 52 / 56, plus the group header's own height at either density). This is the one number in layout slice R whose being wrong turns nothing red: the rendered DOM is measured afterwards so the list self-corrects visually, and what stays broken is arrow-key scroll-into-view landing a row under the sticky header — which `overscan: 10` hides until the list is long. A second test asserts each density's CLASS strings carry its own numbers (`h-[72px]`, the header's spacers == the row's thumbnail / padlock widths), because a class table and a number table that disagree are invisible to every other test. Layer 3: `qa/web/scenarios/s74_daylight_theme.py` reads the computed boxes at both densities. |
| `frontend/src/lib/density.ts` | `frontend/src/lib/density.test.ts` — default, localStorage round-trip, and the fallback for a value that is not a density (which would otherwise index the metrics table with `undefined` and render every row with no height). The store-level round-trip (`setDensity` → localStorage → re-hydrate) is in `frontend/src/store/useAppStore.test.ts`. |
| `frontend/src/lib/groupSummary.ts` | `frontend/src/lib/groupSummary.test.ts` — the two derivations open questions Q4 lets a group header make about itself: the byte total (a plain sum) and the folder suffix (the shared folder's leaf, or a count of folders when members span more than one). Table-tested including the Windows path separator and a trailing separator, both of which would otherwise yield an empty leaf that renders as a bare `·`. Layer 3: `qa/web/scenarios/s74_daylight_theme.py` asserts a total is actually rendered — the manifest never sends one, so a broken sum renders a plausible WRONG figure rather than nothing. |
| `frontend/src/i18n/useDateLocale.ts` | `frontend/src/lib/format.test.ts` — `dateLocaleFor` maps each UI locale to its BCP-47 tag (`en → en-GB` for the REPLY's `14 Mar 2021` order, `zh_TW → zh-TW`) and an unknown locale falls back to the UI default rather than to the browser. `formatDate`'s `locale` argument is OPTIONAL, which is how all three call sites came to pass `undefined` and follow the BROWSER's locale — an English UI printing 「2024年2月1日」, with nothing thrown, nothing red, and nothing visible on an en-* dev machine. Layer 3 is what actually catches that class: `qa/web/scenarios/s75_keep_best_button.py` reads the same Shot Date cell under BOTH UI locales in one run. |
| `frontend/src/components/Toast.tsx` | `frontend/src/components/Toast.test.tsx` — the single-slot undo toast Q5 put in place of a confirm dialog on "Keep best · delete rest", which makes it the whole safety net for a bulk write. Covers: both counts and their singular/plural forms, the zh_TW copy (a toast that falls back to English is the R8 defect), Undo dispatching and being disabled while one is in flight, the ~6s dismissal, the timer **pausing on hover and resuming with the REMAINDER** (not a fresh six), and a second keep-best REPLACING the toast and restarting the clock, and the three sentences of **Keep all** / **Done, as marked**. The store half — the snapshot, the derived counts and the force-locked restore — is in `frontend/src/store/groupDecision.test.ts` (groups) and `frontend/src/store/useAppStore.test.ts` (bulk verbs); the live behaviour is `qa/web/scenarios/s75_keep_best_button.py`. |
| `frontend/src/store/listOnScreen.ts`, `frontend/src/store/writeQueue.ts`, `frontend/src/lib/patchGroups.ts` | `frontend/src/store/listWrites.test.ts` — what the window shows is what the list file holds. Named sequences (a Skip answers after a newer mark, a mark fails under a later group decision, a late reload, an answer that gets lost, another list opened meanwhile, Execute on a list another window changed, an answer of Execute that is older than a saved mark, Keep best right after it), then 2,500 random users with fixed seeds: marks, locks, Skip, Keep best, Keep all, toolbar verbs, Set Action, Undo, reload, list switch and Execute, with answers in random order, random failures and locks set by another window, each once more on a bad line, where a lost answer takes the next reads of the list with it, against `frontend/src/test/fakeReviewServer.ts`. When nothing is waiting the window equals the server, and Execute deleted only files that were shown as delete. `frontend/src/test/pressWitness.ts` watches them without knowing the store: a file gets a delete mark only from a press that showed it so, each press writes at most once and never after a newer one, an Undo brings a delete mark back only on a file its own action had changed and that still holds what it set, an Undo leaves alone every file the user has pressed something on since, no delete mark that got no answer comes up with a later read, or with opening its list, without a message about that file or its group, or an Undo, until the user presses again (`frontend/src/test/broughtMarks.ts`), one press on a group never leaves every file of it marked for delete that was not so before, Keep best never marks the file that is the best of those left (`R-REVIEW-8`; the server in memory works the suggestions out again, as the real one does), and a mark, a group decision or an Undo that is not in the file has been told. Another window can mark a file just before Execute; that Execute, and the answer to its lock question, may delete only what was shown. Not covered: another window that writes at any other moment anything but a lock. |
| `frontend/src/App.tsx`, `frontend/src/components/ResultTree.tsx` | `frontend/src/App.renumbered.test.tsx` — the whole window against `frontend/src/test/fakeReviewServer.ts` while an answer gives the groups other numbers: Execute (only selected) keeps to its files, Keep best from an open menu reaches the group it was opened on, and the focused button stays with its file. Layer 3: s44 (Execute). |
| `frontend/src/lib/clipsInList.ts`, `frontend/src/lib/clipsThen.ts` | `frontend/src/store/clipFollows.rule.test.ts` — the clip of a Live Photo goes with its photo (`R-REVIEW-7`), through the real store against `frontend/src/test/fakeReviewServer.ts`: every way to mark, one request for both, the clip that stays, taking a mark back, locked clips and the two answers to the question, Undo, files that are no clip, and a clip that must go by what is saved and not by a mark that failed. `frontend/src/store/listWrites.test.ts` plays its 2,500 random users once more with Live Photos, and 600 longer ones (40 steps) with larger Live Photos; `frontend/src/test/clipWitness.ts` checks after each press and each saved request that no clip is marked while a still of it stays or as the last one of a kept photo, that none is left behind by its photo, that a mark on a copy takes none that the user had kept, and that no Undo, that of a Skip included, leaves a clip marked whose photo stays. `frontend/src/test/executeWitness.ts` checks at every Execute, and at the end of every run as if he pressed it then, that no clip goes while its photo of the same folder stays, unless he marked the clip by itself after his last Keep or Skip on that photo or left it for its lock. An Undo that lets a photo stay counts as Keep on it, unless the clip was marked and that photo stayed just before the press that is taken back. 600 more users have files that Execute cannot delete: it checks that such a photo has kept its clip. The last 600 also have files that are gone, a folder that is away now and then, copies that are locked, skipped or without a clip, and often choose a photo together with its clip; they execute three times at the end, because one Execute finds what the last one left. The rule they run against is the test server's own; the real one is in `tests/test_live_clips.py`. Layer 3: s85 (with Execute). |
| `frontend/src/lib/undoRows.ts`, `frontend/src/store/touches.ts`, `frontend/src/store/undoActions.ts` | `frontend/src/store/undo.rule.test.ts` — what an Undo, and the answer to a question, may send (`R-REVIEW-6`, `R-EXEC-3`), against `frontend/src/test/fakeReviewServer.ts`: each kind of Undo after a newer mark, after a press that changed nothing or failed, and after one that comes before the Undo is sent, an Undo pressed before a lost answer or waiting behind one, an Undo of a Skip while its prune is on its way, and Execute's lock question when the list has changed as well. `frontend/src/store/notKnown.rule.test.ts` — an answer that got lost while the list cannot be read either: what is told then, what the next read makes of it, and the Undo in between. |
| `frontend/src/store/groupDecision.ts`, `frontend/src/store/presses.ts`, `frontend/src/lib/groupState.ts` | `frontend/src/store/groupDecision.late.test.ts` — a late answer to a decision that has a newer one, or an Undo, after it. `frontend/src/store/marks.late.test.ts` — the rule for every press: each kind of press by name keeps a lock from being asked about late, what is told as not saved, and the ways to a wrong delete mark that were found. `frontend/src/store/groupDecision.test.ts` — deciding a whole group, against a small server in memory that keeps its own state, so each test compares what the window shows with what was saved: the three buttons and their Undo, two quick decisions going out in order, a save that fails, the three answers to the lock question, a list that changed or was closed meanwhile, and Execute waiting for the last mark. `frontend/src/components/ResultTree.handled.test.tsx` — the group leaves the list and the cursor and the preview go to the next one. Layer 3: s83. |
| `frontend/src/store/decideView.ts`, `frontend/src/store/decideLooked.ts`, `frontend/src/components/decide/`, `frontend/src/lib/decide/` | The view **Decide one by one**. `frontend/src/components/decide/DecideView.safety.test.tsx` — the rules that protect files (`R-REVIEW-5`), against a server in memory that throws when a locked file is changed without the question: held keys, the 0.3 s, keep none, locks, clips, videos, failed saves, closing while a save runs. `frontend/src/components/decide/DecideView.otherList.test.tsx` — another list, or the same one with other files, arrives while the view is open or about to open; Enter is pressed before and after React has drawn it. `frontend/src/components/decide/DecideView.late.test.tsx` — an answer that comes after the user has decided the group again, or undone it. `frontend/src/components/decide/DecideView.renumbered.test.tsx` — the list is read again with a group less, so every later number changes (`R-REVIEW-3`): pictures, choices, P and N, Undo, the lock question and a failed save stay with their files. `frontend/src/components/decide/DecideView.test.tsx` — each kind of group, Undo, the way around the groups, the close-up and the keys panel. `frontend/src/App.decide.test.tsx` — the list and the view in one window: which one gets a key, and where the cursor is afterwards. The pure parts have their tests in `frontend/src/lib/decide/`. jsdom has no layout and decodes no picture, so sizes on the screen and speed are not covered here. Layer 3: s84. |
| `frontend/src/store/decideMany.ts`, `frontend/src/store/pageDecision.ts`, `frontend/src/components/decideMany/`, `frontend/src/lib/decideMany/` | The screen **Decide many at once**. `frontend/src/components/decideMany/DecideManyView.test.tsx` presses keys in the real screen with the real stores and a small server in memory, and reads what was saved: when Enter counts, what is taken out, Undo of a page, saves that fail or get lost, and which groups are offered. `frontend/src/lib/decideMany/layout.test.ts` covers how many groups a page has and where an arrow key leads, `totals.test.ts` the reason under a file. Sizes on a real screen are in s88. |
| `frontend/src/store/simple.ts`, `frontend/src/lib/simple/`, `frontend/src/components/simple/`, `frontend/src/Root.tsx` | The simple way. `frontend/src/lib/simple/simple.test.ts` — the numbers, the question for each drive, the same numbers from a part of the pairs and from all, one bar out of the messages of the scan, sizes and times. `frontend/src/store/simple.test.ts` — opening on the last result, on one of an older version or on a clearing that runs, a kept copy that was not saved or is saved late, Stop before anything runs, a list that comes in two pieces, late, or not at all, one that cannot be read for a while or is damaged, a disk that answers late, that nothing is asked while nobody looks at the page, a list that changed, a clearing that was interrupted, why a search could not start. `frontend/src/components/simple/SimpleView.test.tsx` — what the ticks in the question allow, Escape, where the focus goes, the way to the kept files, a question that is still being read when the user looks at another window, what the page says when an answer takes long, copies too large for the bin, a result of an older version, the line about numbers that may still change, the page at the end. How it looks and scrolls: s91. |
| `frontend/src/components/Toolbar.tsx` | `frontend/src/components/Toolbar.test.tsx` — the two NEW behaviours layout slice TB adds, not the restyling (what the strip inherited from `App.tsx` is still covered by `App.test.tsx`, which renders the real `App`). The counted bulk verbs: the label carries the live selection count at 0 / 1 / 3 and in zh_TW, the verbs are disabled at zero, and each dispatches its own decision value. The danger CTA: its label carries the delete-marked count with the right singular/plural, it opens the execute flow, and at zero it is **present but disabled** still reading "Delete 0 files…" — a destructive control that disappears is one that reappears under the cursor. Plus the filter writing to the view-only store field without touching the manifest, and a class-level count of warm-filled buttons (the computed-colour version of that assertion is `s76`). |
| `frontend/src/components/StatusBar.tsx` | `frontend/src/components/StatusBar.test.tsx` — #906's two figures (count + `formatBytes` byte sum, hidden before a manifest loads and shown AT ZERO once one has), the summary `<p>` keeping its own element identity inside the 30px strip (s74 and others read the footer surface through `[data-testid=main-status-bar].closest('footer')`, and the strip must not absorb the new figures), and the density toggle writing BOTH the store and localStorage — persistence is the point of the preference, so a toggle that only changed memory would reset on reload. Also the two switches **Needs your look** and **Handled**: both counts, and that only one is ever on. |
| `frontend/src/components/SimilarityLegend.tsx` | `frontend/src/components/SimilarityLegend.test.tsx` — the state key layout slice E pins under the preview pane. What layer 1 can decide is COMPOSITION: all six states present and in the prototype's order (a legend missing one state is worse than none — the reader concludes the missing pill means something else), each badge carrying the text the row cell would print for that state (both draw the `SimilarityBadge` component, so a legend cannot keep explaining a vocabulary the table stopped using), a meaning phrase per state in both locales, the 74px min-width that belongs to the legend and must not migrate into the shared badge spec, and the (border-style, weight) pairs staying distinct across all six — the grayscale invariant `similarityBadge.test.ts` pins on the spec table, re-asserted on what is actually mounted. Its computed colours and, above all, the fact that it is PINNED (the pane scrolled to its end, the legend's bottom edge still level with the pane's) are layer 3 (`qa/web/scenarios/s74_daylight_theme.py`). |
| `frontend/src/components/execute/AllDeleteBanner.tsx`, `HiddenDestructiveBanner.tsx`, `ExecuteResultSummary.tsx` | `frontend/src/components/execute/banners.test.tsx` — the copy-audit E2/E3 translation contracts (one reorderable template per banner, singular/plural count nouns, the zh_TW word order around the injected jump anchors) plus what layout slice E changed: both banners carry the Q9 caution classes and the ▲ glyph, neither carries an `amber-*`/`yellow-*` utility or a second ⚠ in its copy, the glyph is `aria-hidden` under a `role="alert"` strip, and the post-execute split survives the retone — "Files Not Found" is caution, "Files Failed to Delete" stays danger, and "Files Kept" is neither: what was locked or decided otherwise during the run is listed there, in words, and never in red (#1025). Files that are gone but still marked in the list, or gone although an error was reported, are named in a caution section. That each code of the server has words is pinned by `tests/test_source_probes.py`. Class-level on purpose: the computed rgb values are layer 3 (`s74`), because jsdom cannot tell a live token from a deleted one; what it CAN catch is the regression that actually happened, a banner drifting back onto a utility scale nobody owns. |
| `frontend/src/components/PreviewPane.tsx` | `frontend/src/components/PreviewPane.test.tsx` — what layout slice PV added on top of the #787 two-attempt video contract already pinned there: the 42px title, the basename as a heading (truncated, full name in `title`), the metadata table's exact five LABELS in order, the Shot date formatted in the APP's locale (the optional `locale` argument is how three call sites came to follow the BROWSER — see `i18n/useDateLocale.ts`), the decision block dispatching the same `setDecision` the row control does for both non-default values, its three stacked buttons carrying the row's words with `''` pressed as Keep (the #584 model), a locked row disabling all three with a reason in `title`, the keep-worthiness fill's width, and the score having MOVED out of the metadata table rather than been lost. The #535 invariant test moved with the scroller (now found by `[data-preview-scroll]`, since `img.parentElement` is the 4:3 frame) and gained the frame's aspect class — the second half of that fix. The computed colours, the real aspect ratio and the pane's live 320px width are layer 3 (`qa/web/scenarios/s77_preview_pane.py`); the 288 → 320 default migration is `frontend/src/lib/panelWidths.test.ts`. |
| `frontend/src/lib/toolbarShed.ts` | `frontend/src/lib/toolbarShed.test.ts` — the 1100px manifest-open shed, table-tested AT the boundary (1100 keeps, 1099 sheds), because an off-by-one means either a control vanishing at a width where the strip still fits, or the Delete CTA scrolling off the end at one where it does not. Plus the unmeasured case (`null` / `0` / `NaN` → render everything): jsdom returns zero from every layout API, and a missing measurement must never masquerade as a narrow toolbar and silently remove a control. |
| `frontend/src/lib/rowFilter.ts` | `frontend/src/lib/rowFilter.test.ts` — the toolbar filter's predicate, plus `visibleSelectedPaths`, the selector the bulk-verb LABEL and `applyBulkDecision` both read. The selection survives the filter by design, so it can name rows nobody can see; the tests pin the intersection, that the SELECTION's order is kept (not the tree's), the empty case, and that clearing the filter gives the hidden picks back. One selector for both callers is what keeps the count in the label and the count the write touches from drifting apart. Case-insensitive substring over basename AND folder (a review is driven by where a file came from as often as by what it is called), groups with no match dropped entirely, `member_count` recomputed from the survivors (the group header renders it and derives its size total from the same items), input not mutated, and — the one that is not about matching — the empty filter returning the store's array **by identity**, because every memo in `ResultTree` keys off it and a fresh copy per render would re-sort and re-flatten the tree on each unrelated keystroke. |
| `frontend/src/lib/deleteTotals.ts` | `frontend/src/lib/deleteTotals.test.ts` — #906's count and byte sum across every group. Includes a LOCKED delete row (the lock blocks writes, not the total: Execute will still delete it, so omitting it understates the danger CTA) and a row with a missing size (contributes 0 rather than turning the whole reclaim figure into "NaN"). |
| `frontend/src/lib/deleteConfirmRows.ts` | `frontend/src/lib/deleteConfirmRows.test.ts` — #917's two derivations for the Execute confirm body: the folder buckets (deterministic path order, delete rows only, a deleted Ref row carrying no `refBasename` because it is not a duplicate of itself, and a missing size contributing 0 so the subtotals still add up to the pinned total) and the reason phrase per `SimilarityKind`. The reason table is where the value domain bites: `percent` arrives nullable on BOTH the `percent` and `passenger` kinds, and the naive template renders "null% match" / "another version of null" — visible only to whoever opens the modal on a manifest with a Live Photo MOV or a Ref-less group, i.e. never on the fixture. Both halves are tested. The **scope** argument is the third axis, and the one a reviewer caught rather than a test: the buckets must be narrowed by the same `scope_paths` the execute call sends, or "Execute (only selected)" shows a list and a total describing files it will not touch. Tested at all three scopes (a selection of 1 of 3, a filtered subset, `null`), plus the case that makes the narrowing subtle — the Ref is still named in a reason line when the Ref itself is out of scope. An identical copy promises that the Ref stays only when this run does not delete it, tested at the same scopes. Rendering, pinning and the zh_TW catalog are `DeleteConfirmDialog.test.tsx`; layer 3 is `qa/web/scenarios/s13_execute_action.py` (mixed-manifest phase, both locales + the Execute-selected scope). |
| `frontend/src/lib/scanSummary.ts` | `frontend/src/lib/scanSummary.test.ts` — the menu bar's source name, derived rather than stored because E7 (recent sources) was dropped by design including its scan-history store. Table-tested: the deepest shared folder's leaf, a single shared folder, Windows separators, and the two fallbacks — rows spanning unrelated roots, and no row carrying a folder at all — both landing on the manifest file's own name, then `null` before a manifest is loaded. |
| `frontend/src/components/ResultTree.tsx` (slice TB couplings) | `frontend/src/components/ResultTree.filterDensity.test.tsx` — the filter narrowing the rendered tree (including the group header disappearing with its last row) and the density change forcing `virtualizer.measure()`. The second one is why the file exists: the call is **gated on an actual change**, because `measure()` DISCARDS the size cache, so calling it unconditionally throws away the sizes the first layout pass just measured — which turned `ResultTree.scrollMargin.test.tsx` and `ResultTree.keyboard.test.tsx` red by 16px while this was written. The mock wraps the REAL hook and patches `measure` **once per instance** (it returns the same object every render, so re-wrapping nests the counters and turns one call into N). |
| `app/web/routes/*.py` | Various `tests/test_web_*.py` | Each route module has its own test file (e.g. `tests/test_web_scan_api.py`, `tests/test_web_execute_routes.py`). |

### `qa/web/`

`qa/web/` modules are in `[tool.coverage.run] omit` — they are the layer-3 web
driver harness (Playwright scenario runners, testid constants, invariants) and
cannot be exercised inside the layer-1 test process.

| Module | Where it IS covered |
|---|---|
| `qa/web/testid_constants.py` | Static shape checked by `tests/test_web_dom_probes.py::TestTestidConstants` (CI, no browser); live DOM checked by `test_shell_testids_present` (web-eval-gates CI, `web_probe` marker). |
| `qa/web/_pw.py` | Import isolation checked by `TestImportIsolation`; runtime usage in `web-dom-probe` CI and local Playwright runs. |
| `qa/web/_invariants.py` | Import isolation checked by `TestImportIsolation`; runtime usage in `web-dom-probe` CI and local Playwright runs. **Write-settling contract (#850):** a helper that clicks an affordance which stages state does not return until the API write that click caused has responded — `set_row_decision` waits for its `PATCH /api/decision`, and `click_context_item` waits for the write listed in `_CTX_ITEM_WRITES` (decision / lock / decide-group; items that open a submenu or sit behind a confirm sheet are deliberately absent). The wait is Playwright's `expect_response` on the real response, never a sleep, and a 4xx is not a failure (a locked row answers 409 by design, #733) while a 5xx is. So a scenario may read `GET /api/manifest` immediately after a write helper without racing it — that race was the moving "expected decision 'delete', got ''" family in the then-advisory `web-scenario-batch` job (that job is blocking as of PR #817). |
| `qa/web/scenario_map.yml` | Count/key parity checked by `TestScenarioMapParity` (CI). |
| `qa/web/scenarios/s22_language_switch.py` | `web-scenario-batch` CI (blocking since [PR #817](https://github.com/jackal998/photo-manager/pull/817)) + local Playwright run. Exercises: **en preamble** (forces `ui.locale=en` so the baseline is self-healing after a crashed prior run), English baseline (toolbar text), click `main-lang-toggle` EN→zh_TW, assert `main-scan-button`/`main-execute-button` re-render live, assert persistence after `page.reload()`, first start without `ui.locale` in a zh-TW and in a French browser, each with a scan whose summary in the log must be in that language, restore locale via `PATCH /api/settings`. |
| `qa/web/scenarios/s58_language_switch_preserves_manifest.py` | `web-scenario-batch` CI (blocking since [PR #817](https://github.com/jackal998/photo-manager/pull/817)) + local Playwright run. Exercises: en preamble, scan near-duplicates sandbox, capture pre-switch file row order, click `main-lang-toggle`, assert result tree count+order unchanged after switch (#428 regression guard), restore locale. |
| `qa/web/scenarios/s31_simple_mode_regex.py` | `web-scenario-batch` CI (blocking since [PR #817](https://github.com/jackal998/photo-manager/pull/817)) + local Playwright run. Exercises: scan near-duplicates sandbox; click `main-action-button` to open `action-dialog`; set `action-field-combo`="File Name"; fill `action-simple-op`="contains" + `action-simple-text`="q9"; assert write-through to `action-regex-input` ("q9"); assert `action-match-counter` shows non-zero count (live preview round-trip); set `action-action-combo`="delete"; click `action-btn-apply`; confirm `execute-all-delete-confirm-yes`; assert via `GET /api/manifest` that `neardup_00_q95.jpg` has `user_decision="delete"` and other four rows unchanged. Web parity: 8 scenarios done (`status: done` in scenario_map.yml). Qt mode-toggle radio and keyboard/mnemonic probes (D9/D10/B12) omitted — no web equivalent. ActionDialog component covered for the first time at layer 3; backend `POST /api/action/bulk-decide` covered at layer 1 by `tests/test_web_action_routes.py`. |
| `qa/web/scenarios/s61_actioned_singleton_prune.py` | `web-scenario-batch` CI (blocking since [PR #817](https://github.com/jackal998/photo-manager/pull/817)) + local Playwright run. #686 mixed-bucket singleton prune on the `"ask"` path — seven variants (remove_plain / remove_both / keep / lock_cancel / lock_unlocked_only / lock_apply / lock_apply_remove). **Cancel-discriminator (#702):** `lock_cancel` and `lock_unlocked_only` both HOLD the locked A_keep (resolvePruneLock treats the two verdicts identically) so their raw sqlite state is the same; the discriminating assertion is a `POST /api/prune/candidates` read confirming A_keep is STILL in the `locked` bucket — a mis-wire of either button to the unlock-apply verdict would unlock the row and is caught here, not by the sqlite read. **Mechanism (the load-bearing divergence):** the web execute-tree + remove are single-select, so a single gesture collapses only ONE group; the mixed (plain+actioned) offer is built by ACCUMULATION — finalize-remove A_drop under `prune="never"` (collapses cluster A silently), flip to `"ask"`, finalize-remove B_drop (collapses cluster B) so `maybeOfferPrune` classifies BOTH current singletons via `POST /api/prune/candidates`. The execute dialog auto-closes after each remove, so `_execute_remove` re-opens it (also picks up the renumbered survivor group). Asserts the actioned opt-in checkbox + dynamic "Remove N" label (mixed layout) and the D6 lock gate (`LockConfirmDialog` op="prune"). **Remove-after-Unlock&Apply (#713 = #702 item 4):** `lock_apply_remove` is the only variant that clicks Remove on the lock-confirmed path, so it is the live drive of `computePruneSet` with a NON-EMPTY `lockedToPrune` plus an opted-in actioned bucket — BOTH singletons finalize to `outcome='ignored'` (A_keep via the fold, B_keep via Remove). The lock-resolved dialog is **actioned-only** (A_keep has left the unlocked buckets), so `isMixed` is false and `PruneConfirmDialog` renders **no** opt-in checkbox — verified live before the assertion was pinned; the variant asserts that absence, which is what would catch a regression that left A_keep in the `plain` bucket. **Outcomes read via direct sqlite** — a held singleton (`outcome=''`) is a single-member group the review view filters out, so `GET /api/manifest` cannot observe it (the same reason the FE classifies singletons via the backend, not its own groups). Two generated clusters (`qa/web/_prune_fixtures.py`, ported from the Qt PIL generator). `set_prune_pref` opts each variant into the pref it needs; `reset_scan_persistence` resets `ui.prune_singletons`→`"never"` between scenarios (the cluster-E isolation seam). |
| `qa/web/scenarios/s67_locked_singleton_prune_always.py` | `web-scenario-batch` CI (blocking since [PR #817](https://github.com/jackal998/photo-manager/pull/817)) + local Playwright run. #686 D6 regression guard on the `"always"` path — a locked singleton must STILL pass the lock gate before pruning. One generated cluster: lock KEEP, stage DROP delete, set `prune="always"`, finalize-remove DROP → group collapses to the locked KEEP singleton → the `LockConfirmDialog` op="prune" fires. V1 Cancel holds KEEP (`outcome=''`); V2 Unlock&Apply prunes it (`outcome='ignored'`). In BOTH the `PruneConfirmDialog` must NEVER appear (absence-checked) — the `"always"` path skips it. That absence check is **forward-defensive** (#702): the `"always"` path provably never constructs a `prunePrompt`, so the dialog can only materialise via a future regression; the live D6 correctness is carried by the lock-gate `wait_for` + the sqlite outcome assertion (both with real failure modes). Outcomes via sqlite (held singleton invisible to the manifest API); KEEP stays on disk (ignored, not deleted). Sister of s61's `"ask"` path. |
| `qa/web/scenarios/s12_save_manifest.py` | `web-scenario-batch` CI (blocking since [PR #817](https://github.com/jackal998/photo-manager/pull/817)) + local Playwright run. Qt's **Save Manifest Decisions** reframed as the web's live-persistence **durability guarantee** (#673): the web has no explicit Save step (PATCH /api/decision commits synchronously; GET /api/manifest is stateless), so this verifies the guarantee Qt's Save exists for — stage Delete via the `DecisionControl`, assert the VALUE round-trips (stricter than Qt s12's table-exists-only), then `page.reload()` (wipes the Zustand store → empty state) + reopen the same `.db` and assert the decision survives three ways: re-rendered control shows 'Delete', GET /api/manifest still 1 decision, and a **read-only sqlite read** confirms the `SQLite format 3` header + `migration_manifest` table (Qt structural parity) + `user_decision='delete'` committed on disk. No FE source change — exercises existing live-persist behaviour. The save-as/export-snapshot product question is deferred (filed as a follow-up). |
| `qa/web/scenarios/s38_scan_dialog_invalid_path.py` | `web-scenario-batch` CI (blocking since [PR #817](https://github.com/jackal998/photo-manager/pull/817)) + local Playwright run. Qt #144 (a typed bad path must not silently no-op) ported via the web scan-**failure** surface: fill source row 0 with a non-existent path + a valid output, Start Scan → assert a `role="alert"` scoped to `scan-dialog` **names** the offending leaf + the dialog stays open; then re-fill with a real (empty) temp dir, Start Scan → assert the alert clears + the scan completes with `scan-empty-message` in the still-open dialog (recovery — the failed state is not sticky; #896 keeps an empty result open). Anchors on the semantic `role="alert"` (no testid / FE source change). DIVERGENCES: validation **timing** (web fails the running scan; Qt blocks pre-`+ Add` — exact-parity pre-scan `GET /api/fs/stat` validation deferred as #678 item C) and Qt #216's native "Save Manifest As" Browse dialog (no web analog; output Browse uses the FsBrowser save-mode picker covered by s17). |
| `qa/web/scenarios/s73_action_seed_and_page_scroll.py` | `web-scenario-batch` CI (blocking since [PR #817](https://github.com/jackal998/photo-manager/pull/817)) + local Playwright run. Two owner-trial defects that only a live browser can decide. **#894 (app shell never scrolls):** runs at a **620×400** viewport and **selects a row** before measuring — both are load-bearing, not incidental. The result tree is `contain: strict`, so its virtualised rows contribute zero to layout and can never push the page; only the preview pane's min-content height can, and it is empty until a row is picked. At 1280×720 the pre-fix build looked fine (the pane's ~424px still fit), which is exactly why the bug shipped. Asserts `documentElement.scrollHeight <= innerHeight`, tree `scrollHeight > clientHeight`, then the user-visible symptom directly: `window.scrollTo(0, 1e5)` leaves `scrollY` at 0 and the `<header>` at the same y. Pre-fix measurement on the same fixture: root 571px vs a 400px viewport, header dragged to y=−138. **#893 (Set-Action row seed):** restores the viewport to 1280×800 first (the row context menu is taller than 400px, so its lower items are unclickable at the #894 window — a real but separate clipping issue), right-clicks a file row → "Set Action by Field…" → asserts the Simple text equals the row's basename and the regex line equals its **JS**-escaped form (`frontend/src/lib/regexEscape.ts`; Python's `re.escape` disagrees on `/` and `-`, so the scenario carries its own escaper). Finally fills the regex line and reads it back — both inputs are controlled by the Zustand pattern, so surviving that round trip proves the seed is a starting value and not a lock, which a jsdom test cannot settle for a Radix dialog. |
| `qa/web/scenarios/s71_grid_video_tiles.py` | `web-scenario-batch` CI (blocking since [PR #817](https://github.com/jackal998/photo-manager/pull/817)) + local Playwright run. GroupGrid multi-tile video feature end-to-end, driving the REAL coordinated surface. Scans `clip.mp4` + `clip_twin.mp4` (byte-identical, s05 duplicate-to-observe pattern) → 1 EXACT-dup video group of 2 members. **Branch 1 (grid renders):** click `row-group-{N}` → assert `grid-container` visible, exactly 2 `grid-video-tile-{gid}-{basename}` containers visible, `gmc-bar` controller bar visible. **Branch 2 (per-tile decode, both tiles):** click tile 1 → assert `{tile1}-video` mounts, `readyState >= 2` (HAVE_CURRENT_DATA), `duration > 0`, `currentTime > 0` (click-to-play autoplays); click tile 2 → assert `{tile2}-video` mounts + plays. (Faithful to Qt: a tile is a static poster until clicked; broadcast reaches only MOUNTED tiles, so both are clicked before the group-broadcast branches.) **Branch 3 (group pause/play broadcast):** click `gmc-play-pause` → assert BOTH videos paused; record a paused baseline; click `gmc-play-pause` again → assert BOTH videos advance beyond baseline. **Branch 4 (master scrub via the React-tracked slider setter + keyup):** pause both, then set `gmc-progress-slider` to ~50% via the native value setter and fire `input`/`keyup` (a raw range-input pointer drag is unreliable in headless Chromium; `keyup` exercises the real `onKeyUp`→`seekAll` release path) → read back the committed slider value → poll each tile's `currentTime` within 1.5 s tolerance (keyframe-tolerance; seek commits on release). Open-risk annotations in module header: GROUP_ROW_NOT_SELECTABLE (`selectedGroupId` store field + group-row click handler required), THUMBNAIL_SOURCE (one poster comes from the server, and for the other file the scenario answers 404, so the browser takes the first frame itself; both must have the shape of the clip), CLICK_TO_MOUNT_BROADCAST (broadcast reaches only mounted tiles — both clicked first, matches Qt thumbnail-until-click, avoids an N-way HEVC decode storm), MASTER_SCRUB (release-commit via keyup; React-tracked slider setter). |
| `qa/web/scenarios/s72_apply_best_copy.py` | `web-scenario-batch` CI + local Playwright run. The group-row context-menu item **"Apply best-copy decisions to this group"** (`ctx-apply-best-copy`, [#744](https://github.com/jackal998/photo-manager/issues/744)) — web-only: the Qt right-click equivalent was removed in PR #224, so there is no Qt driver. Scans five files of one photo (`qa/web/_two_copies.py`) as a plain scan with auto-select OFF and first asserts every row starts undecided and unlocked, so nothing the action writes can have been there already. Right-clicks the GROUP row, asserts the item is visible, clicks it, then asserts via `GET /api/manifest`: the top-score row `neardup_00_q95.jpg` is the keeper (`user_decision=''` + `is_locked=True`); every non-keeper stays unlocked; both byte copies of it are `delete`; the two files that were saved again at a lower quality are left untouched, also the one that the scan calls `EXACT` ([R-SCAN-15](behaviour/rules.md)). **Durability:** reloads the page, reopens the SAME manifest through the FsBrowser picker and asserts the per-file state is identical to the post-click state — the write is a SQLite commit, not client-side state. This is the review-time path, and s75 drives the same store action from the group-header button. The group is `handled` after it, also after the reload. Layer 1: `tests/test_group_decision.py` (route + service), `frontend/src/store/groupDecision.test.ts` (store) and `frontend/src/components/ContextMenu.test.tsx` (the item asks about locks). |
| `qa/web/scenarios/s74_daylight_theme.py` | `web-scenario-batch` CI (blocking since [PR #817](https://github.com/jackal998/photo-manager/pull/817)) + local Playwright run. The Daylight theme foundation and the results-tree visuals it carries ([#878](https://github.com/jackal998/photo-manager/issues/878) slice (a)). Everything asserted here is **computed style**, which is precisely what vitest cannot reach: the tokens are Tailwind v4 `@theme` colours that only become real utilities once the CSS pipeline runs, and jsdom never runs it — a jsdom assertion on `bg-app` stays green after the token behind it is deleted. Scans `qa/sandbox/near-duplicates/` (5 JPEGs, one group, plain scan) at 1280×800 and asserts: **(1)** the app root computes to `rgb(245, 239, 230)` = `#f5efe6`; **(2)** every mounted similarity badge reports a real `border-style` from {solid, dashed, dotted} and the `(border-style, font-weight)` pairs are **distinct across the states on screen** — Tailwind v4 scans source TEXT for class names, so an interpolated `` border-${style} `` compiles to nothing and the shape cue a colour-blind user depends on vanishes with no test going red — plus the Ref badge still carries its ★ glyph; **(3)** the group header computes to the warm band `#f3e9d8` with a 4px `#bd6b39` accent left strip; **(4)** staging a real delete through the row decision control turns the row background into `#fdf3f0` and the filename's `text-decoration-line` into `line-through`, with the undecided state asserted FIRST so the tint cannot pass by being on every row. Slice (b) adds three more: **(5)** exactly one decision chip is filled — the active `Delete` segment computes to `rgb(196, 80, 63)` on white ink, an untouched row's active `None` segment to the keep chip `rgb(231, 243, 236)` / `rgb(47, 138, 90)`, and every inactive segment to `rgba(0, 0, 0, 0)`; **(6)** the padlock reads faint `rgb(168, 159, 143)` → solid `rgb(189, 107, 57)` across a real click, with `aria-pressed` flipping false → true (so the retone cannot silently cost the lock its action); **(7)** the score mini bar has a fill width `> 0` and `≤` the cell — a `NaN` width is valid-looking markup CSS silently ignores, and a renamed utility compiles to nothing, neither of which jsdom can see. Layout slice R turned (7) around: the fill is now SOLID, so the assertion is `background-image: none` plus the computed colour `rgb(184, 148, 106)`, because the token behind the gradient's second stop is deleted and a surviving gradient utility would paint nothing. Slice R also adds **(11)** the row's geometry at BOTH densities — row height (and the 6px taller last row of a group, a second number in `estimateSize`), the thumbnail box / radius / border, the decision control's inset track and its selected segment, the padlock hit area, the score track, the folder sub-line's left-truncation `direction` and the mono family on a machine-value cell — then flips the `density` localStorage key to `compact`, reloads, and re-reads the whole set. A density-keyed class table is exactly the shape that renders one density correctly and the other not at all. Slice G adds **(12)** the group header's own geometry: `height 44px` at BOTH densities (the band is the one row that does not compress, so it is read again after the density flip), a 14px/700 title, a derived byte total the manifest never sends, and the Q5 button at 28px on the panel surface — plus the one assertion that is not a class at all, the **gap between the button and the caret's hit area**, which is the arithmetic of two live boxes and which Q5 made a requirement because «a misclick from collapse into a bulk decision is the expensive misclick on this screen». Slice E adds **(13)** two things a vitest cannot decide. The similarity legend is read as a POSITION: the pane's scroller is driven to its end and the legend's bottom edge is then compared with the PANE's (gap ≤ 1px), because at scroll-top a legend riding inside the content column looks identical to a pinned one — plus its five states, their 74px min-widths and their distinct grayscale cues. And the execute dialog's all-delete banner is read as COMPUTED colour after every row in the group is staged delete through the row control (the locked row from (6) is unlocked first, which exercises that path a second time): `rgb(253, 243, 217)` fill, `rgb(107, 78, 18)` ink, a `rgb(227, 194, 100)` frame whose LEFT rule is 3px against 1px elsewhere, radius 8px, 13px/500, a leading ▲ and no second ⚠ — the Q9 role in full, where `bg-caution-bg` in jsdom is a string that spells correctly with the token deleted. The five-way similarity mapping itself is pure logic and is pinned by `frontend/src/lib/similarityBadge.test.ts` (five states → five distinct `(glyph, border, weight)` triples); the score-bar clamp by `frontend/src/lib/scoreBar.test.ts` (null / NaN / out-of-domain), and the chip / padlock class mapping by `DecisionControl.test.tsx` + `LockToggle.test.tsx`. |
| `qa/web/scenarios/s75_keep_best_button.py` | `web-scenario-batch` CI + local Playwright run. The "Keep best · delete rest" button open questions **Q5** promoted from the #744 right-click item onto the group header ([#878](https://github.com/jackal998/photo-manager/issues/878) layout slice G). `s72_apply_best_copy.py` already covers the ACTION's manifest semantics through the context menu; this covers the three things Q5 attached to the BUTTON, none of which a unit test can settle. Scans the same five files as s72 at 1280×800, takes one of the two copies, locks it through its padlock, then clicks the header button. **(1) It never overrides a lock, with no dialog in the way:** the button leaves the locked row out, so it keeps BOTH its decision and its lock and the `LockConfirmDialog` never opens — a different flow through the same store action than the right-click item's question (s83), and only a live run exercises the button's. **(2) The toast says what happened, in the user's language:** Q5 made the toast the replacement for a confirm step, so its sentence is the entire account of a bulk write — the group, the count, «1 locked file unchanged» and Undo, asserted in BOTH locales, because a toast that silently falls back to English is the copy-audit R8 defect one surface over. **(3) Undo actually reverses it:** a jsdom test can prove the button dispatches; only a live run proves the decisions and the locks come BACK — including the lock Keep best put on the keeper, and the group's handled state; that lock is the very lock that would refuse the undo's own decision write unless it is forced. Three more live-only checks ride along, each replacing something a unit test would pass vacuously: **(4)** `aria-expanded` is read either side of the button click and must be UNCHANGED, with a row-title click proving the group still toggles at all — Q5's requirement is that the button is not a misclick into a bulk decision, and the px gap that was asserted here first is satisfied by any viewport once the button is flex-pushed right; **(5)** the toast is hit-tested at a point inside its full-width positioning wrapper but outside its box (must NOT resolve to the toast) and at the box's own centre (must), because losing `pointer-events-none` on that wrapper turns it into an invisible click shield over the tree and nothing throws; **(6)** the Shot Date cell is read under both UI locales in one run. **(7)** With the best copy marked for delete and locked, the button sends nothing, the list file stays as it is, and the status bar says why (`R-REVIEW-8`). The toast's timer, its single-slot replacement and its pause-on-hover are layer 1 (`frontend/src/components/Toast.test.tsx`); the derived byte total and folder suffix are pure functions (`frontend/src/lib/groupSummary.test.ts`); the same-group repeat guard and the locked-count rule are store tests (`groupDecision.test.ts`). |
| `qa/web/scenarios/s76_toolbar_status_density.py` | `web-scenario-batch` CI + local Playwright run. The 52px toolbar and the 30px status strip ([#878](https://github.com/jackal998/photo-manager/issues/878) layout slice TB; closes [#906](https://github.com/jackal998/photo-manager/issues/906)). Five things live here rather than in vitest, each because jsdom cannot decide it. **(1) Computed geometry.** Toolbar `height 52px` with **exactly one** `rgb(168, 90, 44)`-filled control in it — the REPLY's «one filled warm button, so "where do I start" has exactly one answer» is a property of the STRIP, read as a COUNT, so a second accent button fails it; plus the strip must not overflow its own width at 1280px, because its right end is where the only destructive control lives. Status strip `height 30px` at `font-size 11.5px` on `rgb(243, 237, 227)`, and the density control's selected segment on the accent. **(2) The filter against the VIRTUALISED tree.** Rows are windowed, so "hidden" is not a style — the row is not in the DOM at all, and the group header has to go with it. A jsdom filter test proves a predicate ran and nothing more. Asserted in both directions: `q95` leaves exactly the one matching row with its header, a no-match query leaves **0 rows AND 0 headers**, the manifest is byte-identical throughout (the filter is view-only), and clearing restores all five. **(3) The bulk verbs end-to-end.** Ctrl-click two rows through the shared `click_row` / `ctrl_click_row` helpers (a raw centre click lands on the decision control since slice R centred the cells), press the Delete verb, and the MANIFEST has to carry both decisions — then the undo toast, then Undo putting both back. **(4) The density switch and the virtualiser.** Compact re-renders rows at 52px, but `@tanstack/react-virtual` caches a size per index; if nothing re-measures, the total scroll height stays 72px-based and a scroll to the last row lands short. `overscan: 10` hides that near the top, so BOTH halves are read — the row's computed height AND the virtualiser's total size — and then a scroll to the last row. **(5) The filter's reach into the two bulk writes** (round-2 review). Select all five rows, filter to one → the label must read "Set 1 selected:", because the selection survives the filter and a verb pressed under a count of 5 must not write to rows the user cannot see; and the group header's **Keep best** must be DISABLED with its reason in the `title` while filtered, and enabled again once cleared (the false-positive half — a gate that refuses everything looks exactly like one that works). **(6) The narrow-width shed.** At a 1000px viewport the manifest path input and its Open button are absent, and the Delete CTA is REACHABLE — scrolled into view it sits fully inside the viewport and its own centre hit-tests to it — and both controls come BACK at 1280 (a shed that never restores is a removal). Since [#918](https://github.com/jackal998/photo-manager/issues/918) the second stage is asserted as well. At 1000px, Set Action…, the language toggle and Settings are absent and the "⋯" overflow trigger is present. The strip overflows by **zero** px (it was 127px over on CI's fallback stack with only the manifest pair shed). ⋯ → Settings opens the Settings dialog, and ⋯ → 中文 → English switches the CTA label and back. At 1280 all three buttons return and ⋯ is gone. A CTA you must scroll to and a CTA you cannot reach are different failures. **(7) zh-TW.** The CTA, the delete counter, the filter placeholder and the density segment, with an English-leak check, and `ui.locale` restored to `en` in a `finally` because it is a SERVER-side setting (the s75 lesson: leaking it times out every English-reading scenario after this one). The filter predicate, the two totals, the source-name derivation, the bulk verbs' lock split and the label interpolation are all layer 1 (`rowFilter.test.ts`, `deleteTotals.test.ts`, `scanSummary.test.ts`, `Toolbar.test.tsx`, `StatusBar.test.tsx`, `ResultTree.filterDensity.test.tsx`, `useAppStore.test.ts`). |
| `qa/web/scenarios/s77_preview_pane.py` | `web-scenario-batch` CI + local Playwright run. The preview pane ([#878](https://github.com/jackal998/photo-manager/issues/878) layout slice PV; closes [#905](https://github.com/jackal998/photo-manager/issues/905)). Five things live here rather than in vitest. **(1) Computed geometry.** The pane's own width is read off the LIVE box and must be 320px — the width is a property of the flex row (tree + 4px handle + pane), so a constant of 320 and a pane of 288 are both possible at once. The image frame's ASPECT is read as a real ratio from its bounding box (4/3 ± 0.02) rather than from the `aspect-ratio` string, which can be present while a stretching parent overrides it — and an overridden aspect is [#535](https://github.com/jackal998/photo-manager/issues/535)'s portrait oscillation coming back, which the always-on scrollbar only damps. Plus radius 12px, `overflow: hidden`, `object-fit: contain`, the `#24211e` surround as `rgb(36, 33, 30)`, and the title strip at 42px / 11px / uppercase. **(2) The similarity badge sits OVER the surround** — present, and its box inside the frame's, not above it in flow. **(3) The metadata table is exactly five rows** (Name · Folder · Size · Resolution · Shot date) with every value right-aligned in the mono stack; seven rows is what the pane shipped with, and the COUNT is the assertion because an extra row is how a 320px pane silently becomes a scroller. **(4) #905 end-to-end.** Clicking Delete in the PANE turns the pane's own button selected, the ROW's chip to delete, and the MANIFEST to `'delete'` — two surfaces, one store action; a vitest can prove the pane dispatches, only a live run proves the row re-renders from the same state. **(5) The lock gate on a REAL lock.** Locking through the row's padlock is a server round trip, and the pane's three buttons must come back disabled from the state that write produced — with the false-positive half (unlock, assert enabled again), because buttons disabled for everyone look exactly like a gate that works. Riding along: the keep-worthiness bar's 7px track, a fill width `> 0` and `≤` the track (a NaN width is valid-looking markup CSS ignores) with `background-image: none` (the gradient is retired and its second stop's token is gone, so a surviving gradient utility paints nothing); and zh_TW for the title, all five metadata labels, the three decision words (which must be the row control's, from the one `DECISION_VOCAB` table) and the Shot date read under BOTH UI locales in one run, with `ui.locale` restored to `en` in a `finally` (it is a SERVER-side setting — the s75 lesson). The width migration, the five-row composition, the decision dispatch and the lock-disabled state are layer 1 (`frontend/src/lib/panelWidths.test.ts`, `frontend/src/components/PreviewPane.test.tsx`). |
| `qa/web/scenarios/s78_empty_state.py` | `web-scenario-batch` CI + local Playwright run. The empty state ([#878](https://github.com/jackal998/photo-manager/issues/878) layout slice E). No scan and no fixture — the empty state IS the app with nothing loaded, which makes it the cheapest scenario in the batch. At 1280×800: **(1)** the primary CTA is actually primary — computed height 48px, radius 12px, a 15px label, `rgb(168, 90, 44)` on white, where the screen shipped with two identical 32px neutral buttons and in jsdom `h-12` / `bg-warm` are strings that spell correctly with the token deleted; **(2)** EXACTLY ONE accent-filled button on the screen, asserted as a COUNT the way s76 asserts the toolbar's, because a second primary is a property of the screen rather than a class regression on either button; **(3)** the 25px/700 heading (audit E3 — a heading rendered at the body's 14px is the defect filed) and the column's 520px cap (E1), both read off live boxes; **(4)** two owner decisions visible only as ABSENCE — the dropped Q10 safety line and the un-built E7 recent-sources list, checked in BOTH locales, since absence is indistinguishable from "not shipped yet" and the prototype draws both; **(5)** the composition changed but the handlers did not (clicking the primary opens the real Scan dialog); **(6)** the same screen in zh_TW, where the heading and body are NEW keys — exactly what gets added to en.yml alone and renders English inside a Chinese session (copy audit R8) — with the CTA keeping its 48px box under a different label, and `ui.locale` restored to `en` in a `finally` (a SERVER-side setting; leaking it times out every English-reading scenario after this one — the s75 lesson). The composition itself is layer 1 (`frontend/src/App.test.tsx`). |
| `qa/web/scenarios/s79_decision_sort.py` | `web-scenario-batch` CI + local Playwright run. Sort by decision ([#923](https://github.com/jackal998/photo-manager/issues/923), design F3 + the owner's 2026-09-29 rulings). Delete / Skip / Delete are staged through the real row controls so every sort has to move rows. The scenario then asserts, on the MOUNTED order of the virtualised list: **(1)** the Action header cycles Keep first (Keep → Skip → Delete, ties in server order) → Delete first → cleared, and cleared is exactly the server order; **(2)** the header renders `ACTION` + `· KEEP FIRST` through CSS `uppercase`, with the field name unclipped; **(3)** staging Delete on the TOP Keep row moves no row, a 4×4px `rgb(168, 90, 44)` stale dot appears with its tooltip, and the next click re-sorts in place, keeping Keep first and clearing the dot; **(4)** View → Delete first reaches the header, the menu ticks only that entry, and Clear sort restores the server order; **(5)** the zh_TW sub-labels, with `ui.locale` restored in a `finally`. The order function, the #743 tie rule (server order wins ties), the store transitions and the 120ms re-sort slide are layer 1 (`frontend/src/lib/decisionSort.test.ts`, `frontend/src/store/decisionSort.store.test.ts`, `frontend/src/components/ResultTree.decisionSort.test.tsx`). |
| `qa/web/scenarios/s83_decide_groups.py` | `web-scenario-batch` CI + local Playwright run. Deciding groups in the list, on three generated groups of three copies; after each press the SQLite file is read, not the page. **(1)** **Keep all** marks nothing, sets `group_handled` on that group only, the group leaves **Needs your look**, both counts change, and the `D` key marks a file of the NEXT group — the only proof that cursor, focus and shortcuts went on together. **(2)** That mark turns the button into **Done, as marked**; the mark is kept, and Undo gives back exactly the state of before. **(3)** Keep best from the right-click menu on a group with a locked copy asks first: Cancel writes nothing, Unlocked only leaves that file as it was. **(4)** The empty list says why; **Handled** shows all three with their chips. **(5)** After a reload they are still handled. **(6)** Another window marks one more file through the API; **Execute** then answers 409, deletes nothing, says so and shows that mark. |
| `qa/web/scenarios/s84_decide_one_by_one.py` | `web-scenario-batch` CI + local Playwright run. **Decide one by one**, six groups with the keyboard only; the SQLite file is read after each decision. What only a browser settles: the key repeat of a held Enter, the 0.3 s counted from real decoded pictures, the focus going from the list to the view, to the lock question and back, and the first-time keys panel through the real settings file. The groups are written by the scenario instead of scanned, because the two files of a Live Photo are joined by an identifier that only a camera writes; how a scan finds them stays with s11. |
| `qa/web/scenarios/s85_clip_follows_photo.py` | `web-scenario-batch` CI + local Playwright run. Live Photos in the list: the toolbar, a row's buttons and **Keep best** on the photo alone, with the SQLite file read after each press. What only a live run settles is that the photo and its clip reach the list file in one request, that the lock question names a locked clip, that the Undo of **Skip now** brings a clip back without its delete mark when its photo was kept meanwhile, that **Skip now** on the photo unmarks its clip and its Undo marks both again, that **Execute** leaves no clip of a deleted photo on disk and takes none of a kept one, that a clip which stays with a copy of its photo is listed under **Files Kept** and not in red, and that a photo which another program holds open keeps its clip when the real Recycle Bin call fails (Windows only, so not in CI). Layer 1: `frontend/src/store/clipFollows.rule.test.ts`. |
| `qa/web/scenarios/s86_similar_photos.py` | `web-scenario-batch` CI + local Playwright run. Four groups in a list file written by the scenario, with the SQLite file read after each decision. What only a live run settles is that the state from the server reaches the switches, the header and **Decide one by one**, and that a round through the similar photos writes no delete mark. |
| `qa/web/scenarios/s87_ways_of_grouping.py` | `web-scenario-batch` CI + local Playwright run. The list in the other way of grouping, on eight bursts and thirty pairs in a list file written by the scenario. What only a browser settles: the row under the cursor stays at the same height (2 px) there and back, the way is kept in the list file over a reload, and the strip has room for the button at 1280, 1024 and 800 pixels. Then on one burst: both pairs decided, on to the whole burst with the mark kept, and back with Undo. Then the whole burst is decided, once in the list and once in **Decide one by one**, and one mark is taken away from the toolbar; each time the way changes, and Undo must leave every mark, lock and answer in the SQLite file as it was, also of the photo that is in no group now, and the message must count the marks of then. Layer 1: `frontend/src/store/grouping.test.ts` (answers that come late or fail, presses on their way, and the Undo of every kind of decision after a change), `frontend/src/components/grouping/grouping.test.tsx` (cursor, selection and closed groups), `frontend/src/components/grouping/goOn.test.tsx` (the offer when no group is left: which groups are new, a change that fails, and what Undo takes back), `frontend/src/components/decide/DecideView.otherWay.test.tsx` (what the views say about a decision after a change, and which group its Undo opens). |
| `qa/web/scenarios/s88_decide_many.py` | `web-scenario-batch` CI + local Playwright run. A page of groups accepted at once, on eighteen groups in a list file written by the scenario. What only a browser settles: a page of 12 groups at 1440x900 and of 8 at 1280x720 is inside the window with every picture at least 150 px long, Enter counts only after a second, and the marks, the locks and the Undo of a page are in the file. Layer 1: `frontend/src/components/decideMany/DecideManyView.test.tsx`. |
| `qa/web/scenarios/s90_two_shots.py` | `web-scenario-batch` CI + local Playwright run. A real scan of two made-up pairs of photos, twice. What only a live run settles: the answer of the scan's last step reaches **Similar photos** and **Needs your look**, no file is marked with the delete marks of auto-select on, and a second scan with the kept answers gives the same. |
| `qa/web/scenarios/s91_simple_cleaning.py` | `web-scenario-batch` CI + local Playwright run. The simple way from the first page to the files that are gone, on 20 photos written by `qa/web/_simple_photos.py`. What only a live run settles: a real scan writes down the pairs of both kinds, the smaller versions of photos stay and are named, exactly the files that the window showed are gone from the disk and the kept copy is not, and the page loaded again opens on that result. The question over a full bin is asked with made-up numbers. At the end the list is put back to how it is when the app is killed in the middle, and the page says what went. The same list is then made one of an older version: the page still says that, its button names a folder that is away, and ends in a new result once the folder is back. The number of copies too large for the bin is made up in the browser, as no other computer than one with Windows limits its bin. Then a list of 20 pairs, of which the browser holds back the second piece: the numbers and the first examples are there, the question waits, and nothing changes when the rest arrives. At last another program holds the list while the page is loaded, while the user asks to clear, and on the way back from the full window: the page says so each time, and has the result once the list is free. Every other scenario opens the full window: `PWContext.new_page` turns `/` into `/?all`. |

---

### web_probe layer

The `web_probe` pytest marker (`pyproject.toml`) identifies live Playwright
probes that need a **built frontend** (`frontend/dist/index.html`) and a
**Chromium installation** (`python -m playwright install chromium`).

- **Where they run:** the `web-dom-probe` job in `.github/workflows/web-eval-gates.yml`
  (**blocking** since [PR #817](https://github.com/jackal998/photo-manager/pull/817) —
  [#773](https://github.com/jackal998/photo-manager/issues/773) step 3 removed
  `continue-on-error` from every job in that workflow). Not in `tests.yml`.
- **Env gate (`PHOTO_MANAGER_RUN_WEB_PROBE=1`):** the live probe is `skipif`-gated on
  this env var — the same opt-in pattern as the `integration` marker. It is **off by
  default** so the probe does **not** run in the normal local `pytest`. Reason:
  Playwright's sync API leaves asyncio event-loop state that pollutes the asyncio-based
  unit tests (`tests/test_web_scan_bus.py`, the execute mutex) when they share a process.
  The `web-dom-probe` CI job sets the env var; nothing else does.
- **Auto-skip (defence in depth):** even with the env var set, the `pw_empty_state_page`
  fixture in `tests/conftest.py` calls `pytest.skip()` with a clear reason when
  playwright is not installed or `frontend/dist/index.html` is absent. Main CI (which
  lacks playwright and a built frontend) skips cleanly — no errors.
- **Running locally:**
  ```
  # One-time setup (already done if you followed the dev setup guide):
  pip install playwright
  python -m playwright install chromium
  cd frontend && npm run build && cd ..

  # Then (note the env gate — without it the probe skips):
  PHOTO_MANAGER_RUN_WEB_PROBE=1 pytest tests/test_web_dom_probes.py -m web_probe -v
  ```
- **Current probes:** `test_shell_testids_present` — asserts that the 8
  unconditional shell testids (`MAIN_STATUS_BAR`, `MAIN_EMPTY_STATE`,
  `MAIN_SCAN_BUTTON`, `MAIN_EXECUTE_BUTTON`, `MAIN_LANG_TOGGLE`,
  `MAIN_SETTINGS_BUTTON`, `MAIN_MANIFEST_INPUT`, `MAIN_MANIFEST_OPEN`)
  all appear in the DOM when the app is in the no-manifest empty state.
  This grows in later phases as more testids are confirmed unconditional.

---

### Web scenario layer (`qa/web/scenarios/`)

The web port has a dedicated layer-3 equivalent for the React/FastAPI surface.
Each driver in `qa/web/scenarios/<name>.py` exports `def run(*, base_url: str) -> None`
and is registered in `qa/web/scenario_map.yml` with `status: done` and a
`playwright_module:` dotted path.  The runner (`qa.web._batch`) iterates
`ALL_SCENARIOS` (`qa/scenario_ids.py` — the client-agnostic id registry), looks up each entry in the map, and:

- **`status: done`** → imports and calls `run(base_url=…)`.  `AssertionError` → FAIL;
  uncaught exception → ERROR; normal return → PASS.
- **`status: todo` or `status: skip`** → SKIP (never FAIL), so the job stays green
  while scenarios are being ported.
- Playwright not installed → every entry degrades to SKIP.

**CI job:** `web-scenario-batch` in `.github/workflows/web-eval-gates.yml`
(**blocking** since [PR #817](https://github.com/jackal998/photo-manager/pull/817) —
[#773](https://github.com/jackal998/photo-manager/issues/773) step 3 removed
`continue-on-error` from every job in that workflow).  The job builds
the frontend, runs `scripts/make_qa_sandbox.py`, then calls
`python -m qa.web._parallel --workers 3`. That runner deals the scenarios out to
three servers it starts itself, each with its own port, settings, app data and
temp folder, and removes all of it at the end. One failed share fails the run. The
shares are fixed, so a failure can be repeated; scenarios that share files or
settings are listed in its `KEEP_TOGETHER` and stay on one server.

**Running locally:**

```bash
# One-time setup:
pip install playwright
python -m playwright install chromium
cd frontend && npm run build && cd ..
python scripts/make_qa_sandbox.py

# Every scenario (or the ones you name); starts its own servers:
python -m qa.web._parallel

# Or against a server you keep running, for example to look at its log.
# Start the server in one terminal. Use qa.web.serve, not app.web.main: it
# points app data (thumbs, transcodes, logs, delete audit CSVs) at a temp dir
# (#968), so the QA run never writes the owner's real %LOCALAPPDATA%\PhotoManager,
# and removes that folder when it is stopped with Ctrl+C.
python -m qa.web.serve

# Run the batch in another terminal:
python -m qa.web._batch --base-url http://127.0.0.1:8765

# Or run a single scenario by name:
python -m qa.web._batch s01_happy_path --base-url http://127.0.0.1:8765
```

**Parity target and current status:**

| Phase | Target | Status |
|---|---|---|
| Phases 1–3 | Scaffold plus a growing ported subset | Done |
| Phase 4 cutover | Every `ALL_SCENARIOS` id has a `status: done` web driver | Done — 71/71 per `check_qa_parity.py --phase 4` |

**Settings isolation for web scenarios that write `ui.locale`:**
`s22` and `s58` both call `PATCH /api/settings` to write `ui.locale`, which
persists to the server's on-disk `settings.json`.  The server reads settings
from `<repo_root>/settings.json` by default; if the env var `PHOTO_MANAGER_HOME`
is set to a relative path it is resolved against the repo root and the settings
file lives there instead (`app/web/routes/settings.py::_load_settings`).
To prevent live runs from clobbering the real user settings, the batch runner
or CI job launching the server **should set `PHOTO_MANAGER_HOME` to a temp
directory** (e.g. `PHOTO_MANAGER_HOME=/tmp/qa-home uvicorn app.web.main:create_app ...`).
Both scenarios restore `ui.locale` to `"en"` in their `finally` blocks regardless
of test outcome, so back-to-back runs in the same server process are safe even
without the env override — but the override remains the recommended approach for
CI to avoid touching the real settings.json.

The parity counter is enforced by `scripts/check_qa_parity.py` (CI job
`qa-parity-counter` in the same workflow); it fails if the ported count drops
below the floor for the current `WEB_PORT_PHASE` repo variable.

A scenario graduates from `status: todo` to `status: done` once its driver is
written and the CI `web-scenario-batch` job has run it green on the PR that
introduces it.  The `playwright_module` field must be set at the same time
(the batch runner silently SKIPs an entry whose `playwright_module` is null
even when `status: done`).

---

### Top-level scripts

| Module | Status | Where it's covered |
|---|---|---|
| `run_all_linters.py` | **omit** | dev tooling, not user-facing |
| `scripts/check_features_scenario_citations.py` | **omit** (scripts/*) | Guards `docs/features.md`: every `qa/web/scenarios/` citation must name a file that exists, and zero citations may point at the removed desktop tree. Added in [#646](https://github.com/jackal998/photo-manager/issues/646) — on PR A's tip it reports 133 dead citations. Run in CI by `tests.yml` on every PR (its own step, after `pytest`), so a dead citation cannot merge; run it locally after renaming or deleting a driver. |
| `scripts/scan_replay.py` | **omit** (scripts/*) | Groups and marks a scanned library again without reading its photos, to judge a rule change on the owner's library in minutes. `tests/test_scan_replay.py`: a replay equals the real scan it came from with the photos gone, every stored field comes back, facts of another version are refused, `compare` fails on a split or fully marked group, on a file that the scan or Keep best newly marks and on lists of different files, no file is overwritten, and nothing printed names a file. **Residual:** it does not see a change in reading, hashing or EXIF; that a replay equals a scan of a real library is checked by hand on the owner's computer. |
| `scripts/measure_preview_requests.py` | **omit** (scripts/*) | Measures on real photos whether the pictures of the page need a queue per drive ([#887](https://github.com/jackal998/photo-manager/issues/887)). `tests/test_measure_preview_requests.py` runs it on made photos: the bytes it counts are those of the files, the queue lets one photo be read at a time, no photo changes, neither the result nor the output names one, a round with a damaged photo is left out, and a result that cannot be written is said before any photo is read. **Residual:** reads by Windows itself, ffmpeg and LibRaw are not seen, so videos and raw photos are left out. |
| `scripts/run_tests.py` | **omit** (scripts/*) | Runs the unit tests in 4 processes and combines their coverage (the CI pytest step). `tests/test_run_tests.py`: every file pytest collects is in exactly one part, and a failure in one part fails the run |
| `scripts/check_testing_doc_modules.py` | **omit** (scripts/*) | Guards THIS document: every module row in the per-module map above must resolve against `git ls-files`. Added in [#646](https://github.com/jackal998/photo-manager/issues/646), where the cutover left 36 rows describing coverage for files that no longer existed — a stale row reads as coverage. Run in CI by `tests.yml` on every PR (its own step, after `pytest`), so a dead row cannot merge; run it locally after moving or deleting a module. |
| `scripts/memory_probe.py` | **omit** (scripts/*) | `tests/test_memory_probe.py` covers disabled no-op, enabled JSONL schema, the tracked-allocation counter lifecycle, and the ImportError guard pattern; the ctypes Windows memory query and the referrer-dump path need a live app and are exercised by manual probe runs against the fixture. **Residual: the tracked-allocation half (`track_qt_alloc`) has had no caller since #646 removed the desktop client — dead instrument, pending removal** |
| `scripts/generate_probe_fixture.py` | **omit** (scripts/*) | dev tool; deterministic output verified by running it and loading the result into `memory_probe` harness |
| `scripts/bench_web_port.py` | **omit** (scripts/*) | web-port cutover gate (T6): asserts the scan emits `files_per_s > 0` (liveness). Run in CI by the **`bench-sanity` job** (blocking since PR #817) in `web-eval-gates.yml` (`--backend web`, now the only arm). |
| `scripts/bench_thumbnail_latency.py` | **omit** (scripts/*) | web-port cutover gate (T4): (A) route 40 MiB full-res cap → 413; (B) full-res serve of a real ProRAW stays under a peak-RSS budget; (C) warm-cache `size=thumb` p95 ≤ 200 ms. Run in CI by the `bench-sanity` job (blocking since PR #817) in `web-eval-gates.yml` (`--mode all`); (A)+(C) run there, (B) is a **local dev-rig checkpoint** — it needs real ProRAW DNGs in the gitignored `qa/fixtures/raw_local/` (populate via `make_qa_large_source.py --include-large-raw`) and skips when absent (CI has no RAW codecs). **Residual risk:** the `_FULLRES_DECODE_SEM` concurrent-`postprocess` path is *not* exercised — it is unreachable for real ProRAW (40 MiB cap + embedded-thumb fast path serve the file without `postprocess`), so forcing it would test a synthetic regime. The semaphore stands as defense-in-depth for the rare no-embedded-thumb <40 MiB RAW. See the T4 implementation note in `docs/design/web-port-tech-design.md`. |

---

## Adding tests for new features

Three triggers, three test homes:

1. **Pure logic** (no external deps)
   → unit test under `tests/`
   → must clear 70% per-file
   → run on every commit via CI

2. **Touches a boundary** (subprocess, filesystem semantics, third-party
   lib whose behavior varies by version — exiftool, rawpy, pillow-heif,
   send2trash)
   → unit test for our side, mocking the dependency
   → qa-explore scenario covers the happy path (this is the primary
   safety net — see Layer 3)
   → **consider** a layer-2 spot-test only if you can name a specific
   boundary failure mode that's hard to trigger through the UI
   (e.g. exiftool returning malformed output, send2trash on a locked
   file). Default action: don't write one. Layer 2 is on-demand, not
   an obligation.

3. **User-facing flow** (button, dialog, menu, status bar, manifest
   review)
   → extend an existing `qa/web/scenarios/sNN_*.py` driver, OR add a new
   one and register it in `qa/scenario_ids.py:ALL_SCENARIOS` and
   `qa/web/scenario_map.yml`
   → optionally a layer-1 unit test for any pure logic that backs the
   UI behavior (Python under `app/web/`, vitest under `frontend/src/`)
   → if the change touches a behavior several scenarios already
   exercise (status-bar shape, menu enable lifecycle, destructive
   confirm semantics), reach for `qa/web/_invariants.py` instead
   of duplicating asserts. Each existing driver calls one or two of
   these probes — adding a new probe there benefits every scenario
   for free.

---

## Changing UI labels (and not breaking the QA batch)

User-facing strings live in `translations/<locale>.yml` (the i18n
catalog), not in TSX or Python literals. The drivers mostly avoid
coupling to them at all: locators go through `data-testid`, declared once
in `frontend/src/testids.ts` and mirrored in `qa/web/testid_constants.py`.
Text still leaks into two places — **`qa/web/_invariants.py`'s menu-item
table** (menu labels for the manifest-action invariant) and **inline
strings inside individual scenario files** (status-bar regex, dialog body
substrings).

When you rename a button or change a dialog title:

1. **Update `translations/en.yml`** — that's the single source of
   truth for what the app shows.
2. **Update every other `translations/*.yml`** with the matching
   value (or accept that older locales temporarily fall back to
   English until a translator catches up).
3. Grep `qa/` for the old string (`grep -rn "Old Label" qa/`). That's
   your blast radius. Update every match.
4. Run the affected scenario(s) targeted: `python -m
   qa.web._batch sNN_xyz` — fast iteration vs. the full batch.
5. If you rename or add a **testid**, `scripts/check_testid_parity.py`
   (and [`tests/test_testid_parity.py`](../tests/test_testid_parity.py))
   catches a `testids.ts` ↔ `testid_constants.py` mismatch at PR time.

**What the parity check does NOT catch:**

- Inline strings inside individual `qa/web/scenarios/sNN_*.py` files
  (status-bar regex like `r"Removed N items from list"`, dialog body
  substrings). Those are matched by intent rather than exact text and
  live in arbitrary positions.
- A label that changed in `translations/en.yml` while the driver still
  asserts the old copy — nothing static ties the two together; the
  scenario simply fails on its next run.
- A testid that exists in both files but is attached to the wrong
  element — the check verifies the string, not what it labels.

For comprehensive verification before merge, run the full batch:
`python -m qa.web._batch`. The parity check is the cheap, fast,
CI-runnable subset that catches the most common drift class.

---

## Frontend tests (vitest / jsdom)

The React frontend has its own test layer living inside `frontend/src/`.

| Layer | What | Where it runs | Catches |
|---|---|---|---|
| **vitest / jsdom** | Component render tests, hook logic, pure utility functions | `frontend.yml` CI on every PR that touches `frontend/**` | Testid wiring regressions, broken renders, TypeScript type errors, missing imports |

**Running locally:**

```bash
npm --prefix frontend run test            # single run
npm --prefix frontend run test:coverage   # with v8 coverage
```

**Real-browser interaction behaviour — jsdom is a smoke test, not proof.**
jsdom does not implement a real browser's event/portal/focus machinery, so
a vitest test can pass while the actual behaviour in Chromium is wrong. A
concrete example: a portal-dialog dismissal test asserted the dialog's
`open` state flipped to `false` under jsdom and passed — but a live
Playwright run of the same interaction showed the real dialog never
closed, because jsdom doesn't dispatch Radix's real `pointerdown` /
portal / focus events the component depends on. For these behaviour
classes, the qa-web layer-3 Playwright scenario (real Chromium, driven by
`web-scenario-batch` CI) is the only test that counts as proof; treat any
passing jsdom vitest for them as a structural smoke check only:

- Radix/portal open-dismiss behaviour (dialogs, popovers, menus)
- Outside-click and Escape-key dismissal
- Focus trap / focus restoration
- Drag interactions
- Virtualized-list scroll behaviour

**testid parity** (`tests/test_testid_parity.py`)

`frontend/src/testids.ts` is auto-generated from `qa/web/testid_constants.py`
by `scripts/gen_testid_ts.py`.  The parity test in
`tests/test_testid_parity.py` runs under the existing `tests.yml` pytest job
and fails CI if someone edits `testid_constants.py` without regenerating the
TypeScript mirror.  Regenerate with:

```bash
python scripts/gen_testid_ts.py
```

---

## Authoring new QA scenarios

Read [`qa/web/INSTALL.md`](../qa/web/INSTALL.md) for the one-time
Playwright + Chromium setup, then copy the nearest existing driver in
`qa/web/scenarios/` — they share a fixed shape (`run(page, base_url)`,
`failures: list[str]`, testids from `qa/web/testid_constants.py`, shared
asserts from `qa/web/_invariants.py`).

Register the new driver in **both** places or it never runs:

- `qa/scenario_ids.py:ALL_SCENARIOS` — the ordered id registry;
- `qa/web/scenario_map.yml` — id → module, status, and the `notes` field
  that records what the scenario asserts and what it deliberately omits.

`tests/test_all_scenarios_registered.py` fails loudly on any of the four
ways those two can drift apart from each other or from the files on disk.

---

## Probe inventory

**Static probes** live in two files, both run in the main CI job as pure
Python — no Playwright, no server.

[`tests/test_source_probes.py`](../tests/test_source_probes.py) holds the
sweep-shaped invariants: "no file anywhere under these roots may do X",
which has no single call site to test. It is what survives of the old
`tests/test_ui_probes.py` — the probes whose targets outlived the #646
cutover, with their scan roots narrowed to the remaining trees:

| Probe | Invariant |
|---|---|
| `test_probe_scanner_and_infrastructure_popen_declare_creationflags` | No `subprocess.Popen` under `scanner/` or `infrastructure/` omits `creationflags` (#427 — a visible console window on the `--noconsole` build) |
| `test_probe_production_code_does_not_write_literal_keep_to_user_decision` | Nothing writes the literal `"keep"` to `user_decision` (#425) |
| `test_probe_make_row_per_row_stat_budget` | `scanner/dedup.py::_make_row` asks the disk nothing: size and dates come from the hash pass (#474) |
| `test_probe_sse_bus_implements_every_scanprogressbus_method` | `SseScanBus` implements every `ScanProgressBus` method — the Protocol's stub bodies can't be unit-tested (T7) |
| `test_probe_video_tile_video_element_carries_video_testid` | `VideoTile.tsx` still emits the `-video` testid s71 locates |
| `test_probe_zh_tw_translations_are_not_english_passthroughs` + `test_probe_no_legacy_move_wording_in_user_facing_translations` | Translation VALUE sweeps — English passthroughs, and legacy `MOVE` wording in user-facing copy |
| `test_probe_a_list_file_is_opened_in_one_place` | Only `infrastructure/list_file.py` opens a list file, so every connection waits long enough for a slow network drive (#1029) |

[`tests/test_web_dom_probes.py`](../tests/test_web_dom_probes.py) holds
the qa/web scaffold's own invariants:

| Probe class | Invariant |
|---|---|
| `TestTestidConstants` | Every parameterised testid helper (`rowFileTestid`, `rowGroupTestid`, `rowDecisionTestid`, `rowLockTestid`, the all-delete jump) yields the documented kebab shape and stays distinct per group — so a driver can never silently address the wrong row |
| `TestRequiredTestidsParity` | Every name in `REQUIRED_TESTIDS` is defined in `qa/web/testid_constants.py` with the expected kebab value — the static half of the `frontend/src/testids.ts` ↔ driver contract (`scripts/check_testid_parity.py` + `tests/test_testid_parity.py` own the TS half) |
| `TestScenarioMapParity` | `qa/web/scenario_map.yml` and `qa.scenario_ids.ALL_SCENARIOS` agree in count, keys and uniqueness |
| `TestManifestLoadedStatusPattern` | `wait_manifest_loaded`'s status pattern matches `web.status.summary` as rendered from BOTH shipped catalogs (en + zh_TW, read through `infrastructure.i18n.Translator`), and matches no other `web.status.*` string — so a zh_TW scenario can reload a manifest, and the waiter never reports "loaded" while the bar says Loading / Scanning / failed (#910) |
| `TestImportIsolation` | `qa/web/_pw.py`, `_batch.py`, `_invariants.py` and `smoke_test.py` import no Playwright at module level — otherwise the whole scaffold becomes unimportable in the unit job |
| `test_shell_testids_present` (`web_probe` mark) | The live half: the shell testids really are in the rendered DOM. Needs a browser + server, so it is opt-in |

**Live soft-probes** are `print("probe_status: …")` blocks inside
`qa/web/scenarios/sNN_*.py` — s06 / s07 / s08 / s09 / s10 / s13 and
others carry them. They report a measurement the scenario deliberately
does not hard-assert (an exiftool-version-dependent date, a symlink
check that only works on privileged hosts) and are the cheapest way to
observe a value across CI runs before deciding whether it can become an
assertion.

**s12 additionally carries a decision-vocabulary probe that IS
hard-asserted** (copy audit batch 2, 2026-09-18): it reads the three
`DecisionControl` segments and the context-menu Skip item in BOTH
locales — switching `ui.locale` via `PATCH /api/settings` + reload, and
restoring `"en"` in a `finally` so a crash cannot leave the shared
server in zh_TW — printing every observed string before asserting it.
Asserted rather than merely observed because both failure modes are
silent: a surface drifting back to its own words for the three
decisions, and an English label rendering in a zh_TW session.

When a soft probe's target bug is fixed, convert the `print` to
`failures.append(…)` per the comment block in the scenario. A static
probe that is `xfail(strict=True)` flips to XPASS-strict the moment the
fix lands, and the bug-fix PR removes the marker.

---

## Probe layer — authoring a new probe

### When to add a probe

**Rule of thumb:** the bug class bit once and could plausibly recur across a different surface.

A probe targets a *structural invariant* — a relationship between two parts of the codebase that must stay in sync. If you can describe the bug as "A grew without updating B" or "callsite X stopped passing argument Y," that's a probe candidate, not a unit test.

Each of the 7 existing probes owns a different drift class:

| Pattern | Example bug |
|---|---|
| Field list grows without updating a dropdown | [#238](https://github.com/jackal998/photo-manager/issues/238) — Score / Lock / Resolution missing from Select dialog |
| Callsite drops a required keyword argument | [#237](https://github.com/jackal998/photo-manager/issues/237) — `groups=` dropped, numeric panel hidden |
| Within-group labeling emits more than one "Ref" | [#241](https://github.com/jackal998/photo-manager/issues/241) — Live Photo HEIC + MOV both labeled Ref |
| Menu action added without gating on manifest-loaded | [#244](https://github.com/jackal998/photo-manager/issues/244) — `action_by_regex` enabled before manifest opens |
| Bridge proxy not updated to match Protocol | [#175](https://github.com/jackal998/photo-manager/issues/175) / [#182](https://github.com/jackal998/photo-manager/issues/182) — menu item silently no-ops |
| Translation key copy-pasted from en.yml | [#245](https://github.com/jackal998/photo-manager/issues/245) — zh_TW value is English passthrough |
| Removed UI option reintroduced by accident | [#240](https://github.com/jackal998/photo-manager/issues/240) — Execute Mode toggle removed but probe guards the absence |

If the bug fits this pattern: file the issue, then add a probe before or in the same PR as the fix. The probe lets the fix prove it works and the probe lives on as a forward-defensive guard.

---

### Probe flavours — pick one

Two flavours exist. Pick the first one that reaches the invariant.

**1 — Static probe** (`tests/test_source_probes.py` for source-shape sweeps, `tests/test_web_dom_probes.py` for qa/web scaffold shape)

For source-level invariants you can verify by reading the AST, the TS
source or the YAML. Runs as `pytest` in CI on every commit. Fastest,
most reliable.

When to use: callsite passes the right kwargs, list A ⊆ list B, string absent from file, class method set ⊇ Protocol method set, constant declared with expected members.

**2 — Soft live probe** (extension block inside `qa/web/scenarios/sNN_*.py`)

For runtime state only reachable from the rendered DOM — the live
selection, the options actually in a dropdown, element text after a real
operation. Piggybacks on an existing scenario's setup, so it costs no
extra app boot, and runs in the `web-scenario-batch` CI job.

When to use: the invariant requires the app to be running and a DOM (or
API) query to observe.

---

### Static probe — copyable skeleton

```python
@pytest.mark.xfail(strict=True, reason="Bug #NNN — remove marker when fix lands")
def test_probe_<invariant_name>():
    """One sentence: what structural relationship this probe checks.

    Forward-defensive against #NNN recurring: describe what drifts and
    what surface would break silently if left uncaught.
    """
    # Prefer AST text-parse over importing the module — see
    # "Coverage-cascade warning" below.
    src_path = REPO / "app" / "path" / "to_target.py"
    tree = ast.parse(src_path.read_text(encoding="utf-8"))

    collected: set[str] = set()
    for node in ast.walk(tree):
        # Walk ast.Assign AND ast.AnnAssign — see "Common pitfalls".
        target_id: str | None = None
        value_node = None
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            target_id = node.targets[0].id
            value_node = node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            target_id = node.target.id
            value_node = node.value
        if target_id != "MY_CONSTANT" or not isinstance(value_node, ast.Tuple):
            continue
        for elt in value_node.elts:
            if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                collected.add(elt.value)

    assert collected, (
        "Probe could not locate MY_CONSTANT in "
        f"{src_path}. Did the declaration form or name change? "
        "Update the AST walker to match."
    )

    _REQUIRED = {"entry_a", "entry_b"}
    missing = _REQUIRED - collected
    assert not missing, (
        f"MY_CONSTANT is missing entries: {sorted(missing)}. "
        f"See #NNN."
    )
```

**Lifecycle:** when the fix lands, `strict=True` turns XPASS → CI red, forcing the PR to remove the `@pytest.mark.xfail` decorator. After the decorator is gone the probe lives on as a forward-defensive guard.

---

### Soft live probe — copyable skeleton

Inside an existing `qa/web/scenarios/sNN_*.py`, immediately after the setup step whose state you want to inspect:

```python
# ---------- Probe #NNN: <one-line invariant description> ----------
# Currently XFAIL: <what is broken today and why>.
# Promote when fixed: swap the two commented lines below (print → failures.append).
# A `probe_status: PASS` line fails the web-scenario-batch CI job ("Detect
# probes ready for promotion" in web-eval-gates.yml), so the PR that fixes
# bug #NNN has to promote this block in the same PR.
print("step: probe_nnn_<invariant_name>")
observed = _some_dom_query(page)
if not _invariant_holds(observed):
    print(f"probe_status: XFAIL_KNOWN_BUG_NNN — {observed!r}")
    # failures.append(f"#NNN invariant violated: {observed!r}")  # ← promote to this
else:
    print(f"probe_status: PASS — {observed!r}")
    # ^ a PASS here means the bug is fixed: promote the probe.
# ---------- end probe #NNN ----------
```

Once promoted (bug fixed, PR merges), collapse the entire block to the single `failures.append(...)` inside the regular assertion block.

---

### Forcing-function design

Two mechanisms ensure probes never stagnate silently.

**Static probes — `xfail(strict=True)`.**
The moment the bug is fixed the probe emits XPASS. With `strict=True`, XPASS is a CI failure. The bug-fix PR cannot merge until the `@pytest.mark.xfail` decorator is removed.

**Soft live probes — the `probe_status: PASS` grep.**
`web-eval-gates.yml` → `web-scenario-batch` tees the batch output to
`web-batch.log`, and its "Detect probes ready for promotion" step greps
that log for `probe_status: PASS` (case-insensitive) and fails the job,
printing the matching lines. The step went with `qa-batch.yml` in
[#646](https://github.com/jackal998/photo-manager/issues/646) and was
restored in [#890](https://github.com/jackal998/photo-manager/issues/890).
Only the PASS form trips it: the observation lines most web drivers print
(`probe_status: s06 total_files=…`) and `probe_status: XFAIL_KNOWN_BUG_N`
never match.

Both paths produce the CI-red moment that forces the probe lifecycle
forward:

```
Active (bug open)  →  Triggered (bug fixed, probe not promoted)  →  Promoted (permanent guard)
   XFAIL / print         CI red (XPASS strict / PASS grep)            hard assertion
```

---

### Coverage-cascade warning

Static probes should **not** import the module they inspect unless that module is already in coverage measurement. Importing a module for inspection drags its whole import graph into coverage and can tank the 80% gate — see memory entry `feedback_test_import_cascade`.

**Default path:** parse as text via `ast.parse(path.read_text())`. This lets you inspect callsites, constant declarations, and method lists without touching the import graph.

**Exception:** if the module is already measured (check `[tool.coverage.run] omit` in `pyproject.toml`), importing it directly is fine — simpler and less fragile than re-parsing AST. Example: after #293 moved `dialog_handler_helpers.py` out of omit, probe #238 switched from AST to a direct import.

---

### Common pitfalls

#### `ast.AnnAssign` vs `ast.Assign`

Both constant declaration forms exist in this codebase:

```python
MANIFEST_ACTIONS = ("save_manifest", "execute_action")     # ast.Assign
MANIFEST_ACTIONS: tuple[str, ...] = ("save_manifest", ...)  # ast.AnnAssign
```

If your AST walker only handles `ast.Assign`, it silently sees an empty set and the probe "passes" for the wrong reason — the exact failure mode that kept probe #244 green on a broken codebase until #248 caught it. Always walk both forms. The skeleton above includes both.

#### Exempt-list pattern for translation probes

The translation probe (`test_probe_zh_tw_translations_are_not_english_passthroughs`) uses the heuristic: `zh_value == en_value` AND contains Latin letters AND no CJK characters → flag as untranslated. Some strings are legitimately identical in both locales — product names, version format strings.

Pattern: keep a `_TRANSLATION_EXEMPT_KEYS: frozenset[str]` set in `tests/test_source_probes.py`. Any new entry must carry a one-line reason in the PR description (e.g. "brand name", "technical term"). Don't add entries to silence a false positive without verifying the string genuinely doesn't need translation.

---

## Open work

- **Layer 2 is on-demand**, not on the roadmap. Add a spot-test under
  `tests/integration/` (with `@pytest.mark.integration` and a
  `skip-if-binary-missing` guard) the first time a specific boundary
  bug surfaces. Don't pre-build the suite. The boundaries we touch
  (`exiftool` / `send2trash` / `rawpy` / `pillow-heif`) are stable
  enough that proactive coverage would mostly duplicate layer 3.
- **Layer-3 hardening.** [#80](https://github.com/jackal998/photo-manager/issues/80) closed: scenarios for Save Manifest (s12), Execute Action (s13, destructive), Set Action by Field (s14), and right-click context-menu decisions (s15) all merged. Each driver now also calls cross-scenario probes from `qa/web/_invariants.py` (status-bar shape, manifest-actions toggle consistency, destructive-confirm shape) — no maintained extra suite, just lines added inside the existing drivers.
- **CI for layer 3.** [#74](https://github.com/jackal998/photo-manager/issues/74) is done: `web-eval-gates.yml`'s `web-scenario-batch` job runs `qa.web._batch` on every web-touching PR and has been blocking since [PR #817](https://github.com/jackal998/photo-manager/pull/817).

---

## Maintenance

This document should be updated when:
- A module's coverage drops by >5pp (regression worth noting)
- A module is added to or removed from `omit`
- A new layer-2 / layer-3 test home is added (boundary, scenario)
- A residual-risk note becomes stale (e.g., an integration test now
  covers what was previously local-only)

The per-module table is hand-maintained for now. If keeping it in sync
with `coverage.json` becomes a chore, generate it via
`scripts/check_coverage_per_file.py` (extension is straightforward).
