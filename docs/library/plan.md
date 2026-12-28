# Browse, search and labels: the plan (2026-12-28)

Status: proposed, not agreed. Nothing here is built. The de-dup part does not change.

The goal: one photo can have many labels at once, and a person who knows no technical setting finds
it by saying what they remember. Every photo stays where it is.

## What the code has today

| There is | Where | What it means for this stage |
|---|---|---|
| A scan hands out what it learned about every file before it decides anything | `keep_facts` in `core/app_service/scan_runner.py` | The library can be filled from a normal scan. No photo is read a second time and no de-dup rule is touched |
| A fingerprint of the picture without its metadata | `scanner/picture_digest.py`, `scanner/movie_digest.py` | A photo is still known after it is moved, renamed, or given a rating by another program. MP4 and MOV only among videos |
| Coordinates, dates, ratings, keywords and names of people in a file | facts in the same fingerprint (`scanner/facts.py`, `scanner/written.py`) | Read already, then thrown away after the scan. A text of more than 100 letters is kept as a hash only, so that one must be read again |
| A 512 px picture of every photo | `scanner/thumb_store.py` | Made for all, saved only for photos in a group. Enough for the grid and for a picture model |
| A cache of small pictures | `infrastructure/image_service.py`, `housekeeping.py` | Limited to 2 GB and cleared after 30 days without use. A grid of all photos needs a store of its own |
| The record of deleted files | `docs/deleted-files.md` | The folder names of cleared copies become labels of the photo that stayed |
| The list of a scan | `scanner/manifest.py` | Replaced by each new scan, and a file is known by its path only. So labels must not live there |
| Every scan reads every file | `scan_runner.py` | A library that is used every day needs an update that reads new and changed files only |

There is no screen that shows photos outside a group, and no search beyond a filter on names.

## The parts

**1. A library file of its own**, `library.sqlite`, on the local disk in the data folder of the app.
It is never replaced by a scan.

- `photo`: a permanent number. One picture is one photo, however many copies of it there are.
- `file`: where the copies are: path, size, time, SHA-256, fingerprint, and whether it was there last time.
- `label` and `photo_label`: what is said about a photo, by whom (a person, the file, a folder name, a
  model with its version) and how sure it is.

**2. The same photo after a change.** Tried in this order: same SHA-256; same fingerprint of the
picture; the chain in the record of deleted files. Photos that only look alike are never joined.
A file whose picture changed at the same path (an edit) keeps the photo when the date taken is
unchanged; if not, it is a new photo and the old one is "not found". A drive that does not
answer never makes a photo "not found".

**3. Nothing a person wrote is lost.**

- A label by a person is also added to a text file that only grows, as the record of deleted files
  does. The database can be built again from it.
- A checked copy of the library each day it changed, with older ones kept thinner. A second place, for
  example the NAS, once the user picks one.
- An export that other programs read (XMP and CSV), into a folder of its own, never beside the photos.
- What a model said is kept in a second file. It can be made again and needs no backup.
- A model never replaces or removes what a person said. A label that a person took away stays away.

**4. The search joins three ways** and shows why each photo was found. Each reason can be taken away
with one click.

| Way | "photos of eating hot pot with the family that winter" |
|---|---|
| Time: fixed rules, also for seasons, holidays and the lunar calendar | winter; no year was said, so all winters, one after the other |
| Words: folder names, file texts, labels, places, later people | hot pot, family |
| The picture: a model on this computer that knows text and pictures | photos that show hot pot, also in a folder that does not say so |

In the first version "family" works only where a folder name or a label says it. No language model
is needed to understand the sentence.

**5. The model can be changed.** Its numbers are stored with its name and version, so another one can be
tried on the same questions.

## Choice of tools

"Excerpt" means that the page could not be opened from the cloud session and only a search result
quoting it was read, on 2026-12-28. Check those again before a licence matters.

| Task | Choice | Why | Read |
|---|---|---|---|
| Store | SQLite | Python has it. Its makers intend to support it [through 2050](https://sqlite.org/lts.html), and the [Library of Congress](https://www.loc.gov/preservation/digital/formats/fdd/fdd000461.shtml) lists it as a preferred format for datasets. It must be on a local disk: its [WAL mode](https://sqlite.org/wal.html) does not work over a network | excerpt |
| Text and pictures, first to try | SigLIP 2, base, 224 px | Apache 2.0, many languages. A community copy is [58 MB for pictures and 296 MB for text](https://huggingface.co/alexwang24/siglip2-b16-web) | excerpt |
| Second to try | [Mistral Multimodal Embed 1B](https://huggingface.co/mistralai/Mistral-Multimodal-Embed-1B) | Apache 2.0, of 2026-11-30. Its makers report 59.7% first hits in 36 languages. About [0.84 GB in its smallest form, and no official ONNX file yet](https://github.com/huggingface/transformers.js/issues/2009) | model card: excerpt; issue: opened |
| Run the model | [ONNX Runtime](https://pypi.org/project/onnxruntime/) 1.32.0 | MIT, about 17 MB on Windows, no graphics card needed | opened |
| Split the text | [tokenizers](https://pypi.org/project/tokenizers/) 1.0.1 | Apache 2.0, 1.8 MB | opened |
| Places | [GeoNames](https://www.geonames.org/export) | CC BY 4.0, works without a network | excerpt |
| Faces, later | [YuNet](https://github.com/opencv/opencv_zoo/tree/main/models/face_detection_yunet) and [SFace](https://github.com/opencv/opencv_zoo/tree/main/models/face_recognition_sface) | MIT and Apache 2.0 | opened |

How well any of these understands **Traditional** Chinese was not found. The numbers of
[Immich](https://docs.immich.app/features/searching/) are for Simplified Chinese: SigLIP 2 large finds
70.5%, the best model there 79.7% (excerpt; the base size was not in it). The speed on an ordinary
computer was not found either. Both are measured before the model is built in.

### Not chosen

| | Why not |
|---|---|
| Install Immich instead | It needs Docker, and its makers [strongly advise against](https://docs.immich.app/install/requirements/) other systems than Linux. When a file of an outside folder is moved, [its albums and other data are lost](https://docs.immich.app/features/libraries/) (both excerpts). It would not know the folder names of cleared copies |
| The search of Windows Photos | Only on [Copilot+ computers](https://blogs.windows.com/windows-insider/2025/06/06/ai-powered-relight-and-search-now-available-in-microsoft-photos/). Traditional Chinese and a NAS were not confirmed (excerpt) |
| Synology Deep Search | Lists no NAS folders, and needs a strong graphics card (research of 2026-12-27) |
| The best model for Chinese in the list of Immich | [Non-commercial licence](https://huggingface.co/visheratin/nllb-clip-large-siglip) (excerpt) |
| The face models of InsightFace | [Research use only](https://www.insightface.ai/solutions/face-recognition-licensing) (excerpt) |
| Labels in the list of a scan | The next scan replaces it |
| Labels in the photos | Changes originals; a stop in the middle can damage one |
| The full-text index of SQLite for Chinese | It finds [nothing for fewer than three letters](https://sqlite.org/fts5.html), and most Chinese words have two. Tried here: 0 hits for a word of two letters |

## Speed

Measured on a made-up library in the cloud container (SQLite 3.55, 3,000 labels, 3 for each photo):

| | 40,000 photos | 200,000 photos |
|---|---|---|
| Any place in the timeline, 200 photos | under 0.1 ms | under 0.1 ms |
| Number of photos in each month | 6 ms | 34 ms |
| A word of two letters and a season | 13 ms | 74 ms |
| Size of the file | 8 MB | 39 MB |

This says that the database is no obstacle. It says nothing about a real disk or a real window.

## Order of work

Each line is one small PR or a few. The screens are drawn and shown to the owner before they are built.

1. The library file: permanent numbers, filled by a scan, daily copy. Nothing to see yet.
2. Labels from folder names, from the record of deleted files, and from the files themselves. A date in
   a folder name is a guess for a photo that has none, and is shown as one.
3. The browsing screen: all photos by time, those without a date in a part of their own, large view, folders and labels, own labels for many photos at
   once. It becomes the first page; clearing copies becomes one of its tools.
4. Search by time and words.
5. Names of places from the coordinates, without a network, also in the search.
6. Search by what a picture shows, if the test below says so.
7. An update that reads new and changed files only.

These seven are the first usable version. After it: people, then text in pictures.

Shared code that this touches: one more receiver for `keep_facts`, and in step 7 the reading part of
the scan. Each in its own PR.

## When it is good enough

| Question | Passed when |
|---|---|
| 20 to 30 sentences that the owner would really say | for at least 8 of 10, a right photo is among the first 20 |
| Time until the first photos show | under 0.3 s on the owner's computer |
| Files moved, renamed, given a rating, cleared as copies | no label lost, on a copy of real photos |
| The library file deleted | all that people wrote is back from the copy or the text file |
| The originals | not one byte changed, compared by SHA-256 before and after |

The bar of 8 in 10 is a proposal. The answers to the sentences stay on the owner's computer; only the
scores leave it.

## To run on the owner's computer

Done on 2026-12-28 with `count_facts.py`, on a full scan of 40,241 files (31,072 different contents):

| | Number | With a date | With a place |
|---|---|---|---|
| Photos | 27,024 | 24,164 (89%) | 8,304 (31%) |
| Videos | 4,048 | 4,031 (100%) | 2,877 (71%) |

- The rule was: names of places move into the first version when at least 3 of 10 photos have a place.
  With 31% they do. That is close, and copies that differ in their bytes are counted more than once. With
  the videos it is 36%.
- 2,860 photos have no date in the list, so the timeline needs a part for them.

After the model is approved: photos per second without a graphics card, and the score of both models on
the sentences. At 4 photos per second, 28,000 photos take about two hours in the background. Slower
than 1 per second (8 hours) is too slow, and then a smaller model or fewer photos come first.
