# Browse, search and labels: the plan (second version of 2026-12-28, decisions up to 2027-01-02)

Status: the [search trial](https://github.com/jackal998/photo-manager/blob/claude/dazzling-bardeen-bc5ws0/docs/library/trial.md) is a page of its own on a branch of its own.
Of "Order of work", step 1 ([library-file.md](library-file.md)) and the browsing part of step 3 are in use since 2027-01-02.
The search, which is step 2 and the rest of step 3, is being built ([search.md](search.md)). The de-dup part does not change.

The first version put folder names, labels and time first and the content of the pictures sixth. The
owner turned that around: nobody can list beforehand what they will look for (a scene, a waterfall, a
colour, a material, a company, all of one building project). So the content comes first, there is no list
of categories, and a vague clue must be enough to start.

The goal: from a vague clue to all the photos and videos that belong to it, at once, for a person who
knows no technical setting. Every photo stays where it is.

## Decided by the owner (2026-12-29)

- **Everything runs on the user's own computer, with small models that an ordinary computer can carry.** No photo,
  small picture, file name or folder name goes to an AI service on the internet. This is a reason to buy the program, not only
  a limit: sending a library to a large model is easy, and is a risk for safety and privacy. So a model that
  needs a graphics card or a service is not chosen, also when it is better. When a small model does not know a word, the user narrows by
  looking, or teaches a name.
- The library file and the browsing screen are built now, and do not wait for the bars in "When it is good enough"
  (2027-01-02). Browsing must be fully usable without any search. Steps 4 to 7 come after the owner has used
  steps 1 to 3.
- The search is installed in full: SigLIP 2 with the large text half, `onnxruntime`, `tokenizers`, and the list of places of
  GeoNames (2027-01-02).
- Labels are not written into the originals. An export may come later.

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
- `label`: what a person said about a photo. What a model said is kept in a second file, see part 3.

**2. The same photo after a change.** Tried in this order: same SHA-256; same fingerprint of the
picture; with step 4, the chain in the record of deleted files. Photos that only look alike are never joined.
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

**4. Every photo and video is taken apart into traces.** No trace is a category. Any sentence, any
photo and any part of a photo can be compared with all of them.

| Trace | Finds | How |
|---|---|---|
| The whole picture | scene, landscape, daylight, mood | one vector of a model that knows text and pictures |
| Parts of the picture | a motorcycle in a corner, a logo, a material | the same model on a fixed set of crops |
| Letters in the picture | company, brand, project, the flag of a tour group | text recognition on the photo in a larger size; the words are searched as words |
| Colours | "mostly blue", "that red" | measured from the picture, no model |
| One certain person, pet or thing | the same one again | a vector of a face, or of the crop |
| What is around it | time, place, folder names, photos of the same hour | from the file and the library |
| A video | all of the above at several moments | later also what is said in it |

**5. A name is taught, not foreseen.** A model cannot know the name of a pet, a person or a project that
nobody ever wrote down. The user picks a few photos and gives them a name. The app learns from their
traces what they have in common, and offers more. The same way serves a person, a pet, a group, a
material or a project, so no new kind has to be programmed. What the user confirms is a label by a
person; what the app offers is a guess, and is shown as one.

**6. A vague clue is narrowed by looking.** The first answer shows different kinds of hits, not twenty
of the same moment. Then "more like this", "not this", or a second clue. From one right photo the user can
go on to the same day, the same place, the same look or the same person. For "everything of that project"
this matters most: a few photos show its sign, and the others are tied to them by place, time and look.

**7. The model can be changed.** Its numbers are stored with its name and version. The pictures of 512 px
stay, so another model needs no original. Letters are the exception: 512 px is too small for most of them, so
they are read from the photo itself, once.

### What this cannot promise

- "All" is never certain. A search by likeness puts the likely ones first; it does not know where to stop.
  The user sees where the sure ones end.
- A thing that covers a very small part of a photo can be missed, also with crops.
- A name that is in no picture, no file and no folder name must be taught once.

### What others found

Read on 2026-12-28 as excerpts of search results, not as whole pages.

| Finding | Source |
|---|---|
| Fixed crops beside the whole picture improve the search on CLIP, SigLIP and SigLIP 2. The gain is best for things that cover 2 to 5% of a picture | [MINER](https://arxiv.org/abs/2609.27142) |
| In the yearly contest on searching a life in photos, vectors of pictures did better than descriptions written by a language model | [lifeXplore 2025](https://dl.acm.org/doi/10.1145/3729459.3748695) |
| Saying "like this" and "not like this" finds clearly more than one search without it | [Relevance feedback for CLIP](https://arxiv.org/abs/2404.16398) |
| Learning from such answers works on 100 million pictures in under 0.3 s on one processor core | [Exquisitor](https://arxiv.org/abs/1904.08689) |
| A few example pictures are enough to teach such a model a personal name | [This is my unicorn, Fluffy](https://arxiv.org/abs/2204.01694) |
| These models mix up which colour belongs to which thing, so colour needs a trace of its own | [Language-guided invariance probing](https://arxiv.org/abs/2511.13494) |

## Choice of tools

"Excerpt" means that the page could not be opened from the cloud session and only a search result
quoting it was read, on 2026-12-28. Check those again before a licence matters.

| Task | Choice | Why | Read |
|---|---|---|---|
| Store | SQLite | Python has it. Its makers intend to support it [through 2050](https://sqlite.org/lts.html), and the [Library of Congress](https://www.loc.gov/preservation/digital/formats/fdd/fdd000461.shtml) lists it as a preferred format for datasets. It must be on a local disk: its [WAL mode](https://sqlite.org/wal.html) does not work over a network | excerpt |
| Text and pictures, first to try | SigLIP 2, base, 224 px | Apache 2.0, many languages. A community copy is [58 MB for pictures and 296 MB for text](https://huggingface.co/alexwang24/siglip2-b16-web) | excerpt |
| Second to try | [Mistral Multimodal Embed 1B](https://huggingface.co/mistralai/Mistral-Multimodal-Embed-1B) | Apache 2.0, of 2026-11-30. Its makers report 59.7% first hits in 36 languages, and say it is not made for text in pictures. About [0.84 GB in its smallest form, and no official ONNX file yet](https://github.com/huggingface/transformers.js/issues/2009) | model card: excerpt; issue: opened |
| Left out on 2026-12-29: too large for an ordinary computer | [Qwen3-VL-Embedding 2B](https://huggingface.co/Qwen/Qwen3-VL-Embedding-2B) | Apache 2.0, more than 30 languages, 4.3 GB | excerpt |
| Run the model | [ONNX Runtime](https://pypi.org/project/onnxruntime/) 1.32.0 | MIT, about 17 MB on Windows, no graphics card needed | opened |
| Letters in pictures | PP-OCRv5, small form | One model for Traditional and Simplified Chinese, English and Japanese, [about 16 MB; its makers measure 84% right for Traditional Chinese](http://www.paddleocr.ai/latest/en/version3.x/module_usage/text_recognition.html). [Apache 2.0](https://github.com/PaddlePaddle/PaddleOCR), and the makers publish the ONNX files themselves. In the trial since 2026-12-29 | opened |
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

## The licence of the list of meanings

`meanings.xz` of the trial says what a Chinese word can mean. It is made from the Chinese entries of the English Wiktionary,
by way of kaikki.org. It is not in the app, and this part does not put it there.

**This is a reading for the owner to decide on, not legal advice.** All pages quoted here were opened and read on 2027-01-02.

**In short:** the list may ship in an app that is sold. The app names the source, says that the list was changed, and leaves the
list under CC BY-SA 4.0. As read here, the app's own code stays under its own terms, as long as the list stays a file of its own.

### 1. Which licence covers what

| What | Licence | The passage |
|---|---|---|
| The text of Wiktionary | CC BY-SA 4.0 and GFDL | "The original texts of Wiktionary entries are dual-licensed to the public under both the Creative Commons Attribution-ShareAlike 4.0 International License (CC-BY-SA) and the GNU Free Documentation License (GFDL)." ([Wiktionary:Copyrights](https://en.wiktionary.org/wiki/Wiktionary:Copyrights)) |
| The data of kaikki.org | the same two | "This data is made available under the same licenses as Wiktionary - both CC-BY-SA and GFDL." ([kaikki.org, "Copyright and license"](https://kaikki.org/dictionary/)) |
| The program that extracts it, wiktextract | MIT. It covers the program, which the app would not contain | "It is licensed under the MIT license." ([PyPI](https://pypi.org/project/wiktextract/)) |

- The page of Wiktionary calls itself "outdated" and "a draft proposal". The binding text is that of the
  [Terms of Use, part 7](https://foundation.wikimedia.org/wiki/Policy:Terms_of_Use), and it says the same: contributors license
  their text under both, and "Reusers may comply with either license or both."
- **CC BY-SA 4.0 is the one to take.** Imported text may be under CC BY-SA and not under the GFDL, and the Terms ask that changed text is licensed
  "under CC BY-SA 4.0 or later".
- kaikki.org names no version of CC BY-SA. It points to the page of Wiktionary, which says 4.0.
- **One open point.** kaikki.org says of the file that was used: "additional data merged from other sources", without naming them,
  and marks it "DEPRECATED", to "be removed in the near future" ([page of the Chinese data](https://kaikki.org/dictionary/Chinese/)).
  Before a sale, build the list anew from the [raw data](https://kaikki.org/dictionary/rawdata.html), which the site calls
  "the unprocessed wiktextract data".

### 2. May it ship in an app that is sold?

**Yes.** The Terms of Use: "these licenses do allow commercial uses of your contributions, as long as such uses are compliant with
the terms of the respective licenses." The [summary of the licence](https://creativecommons.org/licenses/by-sa/4.0/deed.en) allows
to share and adapt "for any purpose, even commercially".

**What has to be named** ([licence, section 3(a)](https://creativecommons.org/licenses/by-sa/4.0/legalcode.en#s3)):

| To name | The passage | Here |
|---|---|---|
| Who made it | "identification of the creator(s)" | The contributors of Wiktionary. The Terms accept a link "to the page or pages that you are reusing (since each page has a history page that lists all contributors, authors and editors)" |
| Where it is from | "a URI or hyperlink to the Licensed Material" | en.wiktionary.org; the page of a word is `en.wiktionary.org/wiki/` and the word |
| That it was changed | "indicate if You modified the Licensed Material" | selected, shortened, rearranged |
| The licence | "include the text of, or the URI or hyperlink to, this Public License" | the link to CC BY-SA 4.0 |
| No warranty | "a notice that refers to the disclaimer of warranties" | a few words: it comes without warranty |

kaikki.org asks for a citation in academic work only, and says that a link "would also be greatly appreciated". Naming it costs nothing.

**Where:** "in any reasonable manner based on the medium, means, and context". Three places fit: the "About" page, `THIRD_PARTY_NOTICES.md`, and the
first lines of the list itself, so that a copy of the list keeps them. The list of the trial has such lines already; the warranty and the
history pages are missing there.

**How far share-alike reaches:**

- **The list: yes.** It is the text of Wiktionary "altered, arranged, transformed" (section 1, "Adapted Material"). So it must be under
  "a Creative Commons license with the same License Elements, this version or later" or a compatible one (section 3(b)).
- **The app: no, as read here.** Share-alike binds what is "derived from or based upon" the text. The code that looks a word up is not.
  Creative Commons says of works put side by side: "You may choose a license for the collection, however this does not change the
  license applicable to the original material" ([FAQ on collections](https://creativecommons.org/faq/#if-i-create-a-collection-that-includes-a-work-offered-under-a-cc-license-which-licenses-may-i-choose-for-the-collection)).
  And of a database with such content: the licences "do not require the collection or the compilation itself to be made available under
  an SA license" ([FAQ on databases](https://creativecommons.org/faq/#if-cc-sa-licensed-content-is-included-in-a-database-does-the-entire-database-have-to-be-licensed-under-an-sa-license)).
- **This is the least certain point.** No passage speaks of a list inside a program that is sold, and the FAQ says that what counts as an
  adaptation "depends on applicable law". It is the one question worth putting to a lawyer before a sale.

**What keeps the app on the safe side:**

- The list stays a file of its own that the app reads. It is not written into the code.
- It is not mixed with another list, such as the owner's own words or the places. A mixed list may fall under CC BY-SA as a whole
  (section 4(b) says so for databases protected by database rights).
- The terms of sale do not forbid copying the list, and no copy protection locks it: "You may not offer or impose any additional or
  different terms or conditions on, or apply any Effective Technological Measures to, Adapted Material" that restrict these rights
  (section 3(b)). So a buyer may pass the list on, also for free. A shop that locks every file it sells needs a look first.
- Nothing suggests that Wiktionary stands behind the app (section 2(a)(6)). The name as the source is enough; no logo.
- A mistake can be repaired: the rights end with a breach, and come back when it is "cured within 30 days of Your discovery" (section 6(b)).

### 3. What the app would show

For the "About" page, with the addresses as links:

> **English:** The meanings of Chinese words come from Wiktionary (https://en.wiktionary.org), by its contributors, who are listed in the
> history of each word's page, and were extracted by kaikki.org (https://kaikki.org); we selected, shortened and rearranged them. This list, but not the
> app, is licensed under CC BY-SA 4.0 (https://creativecommons.org/licenses/by-sa/4.0/): you may copy and change it under that licence. It comes without warranty.

> **繁體中文：** 中文詞義取自英文版維基詞典 Wiktionary（https://en.wiktionary.org），作者為其貢獻者，列於各詞頁面的編輯歷史；資料由
> kaikki.org（https://kaikki.org）擷取，再經我們挑選、縮短並重新編排。這份詞義清單（不包含本程式）採用「創用 CC 姓名標示─相同方式分享 4.0 國際」授權
> （https://creativecommons.org/licenses/by-sa/4.0/deed.zh-hant），你可以依該授權複製和修改；清單不附任何保證。

### For the owner to decide

1. Whether the list goes into the app at all, on these terms. Nothing is built before that.
2. If yes: build it anew from the raw data, and ask a lawyer about the app's own code before the first sale.

## Speed

Measured on a made-up library in the cloud container (SQLite 3.55, 3,000 labels, 3 for each photo):

| | 40,000 photos | 200,000 photos |
|---|---|---|
| Any place in the timeline, 200 photos | under 0.1 ms | under 0.1 ms |
| Number of photos in each month | 6 ms | 34 ms |
| A word of two letters and a season | 13 ms | 74 ms |
| Size of the file | 8 MB | 39 MB |

Comparing one clue with every trace, one after the other, no index (made-up vectors of 1,024 bytes):

| | 1 core | 4 cores | Memory |
|---|---|---|---|
| 200,000 traces, about what 31,000 photos and videos make with 6 or 7 each | 49 ms | 11 ms | 0.2 GB |
| 1,000,000 traces | 258 ms | 70 ms | 1 GB |

This says that neither the database nor the comparing is an obstacle. It says nothing about a real disk, a
real window, or the time the model needs to read the sentence. The slow part is making the traces, once
for each photo, in the background.

## Order of work

**First a trial, before any screen is built.** A plain page on the owner's computer, on the real photos:
type anything, see pictures, say "more like this" or "not this". It reads the photos and writes only into a
folder of its own. It answers whether this works in Traditional Chinese, which model is good enough, and
which traces are worth their time. It starts with the smallest model, whole pictures, parts and colours; letters
and the second model follow only if the first answers leave a gap. If it disappoints, the plan changes before much is built on it.

Then, each line one small PR or a few, with the screens drawn and shown before they are built:

1. The library file: permanent numbers, daily copy, filled from a normal scan. Then the small pictures kept and a
   place for the traces, in a second file.
2. Whole picture, parts and colours of every photo and video, made in the background. It can be stopped and
   goes on where it was.
3. The browsing screen with one search field: all photos by time, search by any sentence or by a photo,
   "more like this", "not this", same day, same place.
4. Names that are taught with a few photos, and labels for many photos at once.
5. Letters in pictures, folder names (also of cleared copies), texts in files, time and places in a sentence.
6. The same person, pet or thing again.
7. An update that reads new and changed files only.

The first usable version is 1 to 5 and 7. Photos without a date (2,860) get a part of their own in the
timeline.

Shared code that this touches: one more receiver for `keep_facts`, and in step 7 the reading part of
the scan. Each in its own PR.

## When it is good enough

| Question | Passed when |
|---|---|
| 20 to 30 clues that the owner would really have, vague ones too | for at least 8 of 10, a right photo is among the first 20 |
| Clues where the owner wants all of it (a project, a pet) | after at most 5 answers of "like this" or "not this", at least 8 of 10 of the photos they know of are found |
| Time until the first photos show | under 0.3 s on the owner's computer |
| Files moved, renamed, given a rating, cleared as copies | no label lost, on a copy of real photos |
| The library file deleted | all that people wrote is back from the copy or the text file |
| The originals | not one byte changed, compared by SHA-256 before and after |

Both bars of 8 in 10 are proposals. The clues and their answers stay on the owner's computer; only the
scores leave it.

## To run on the owner's computer

Done on 2026-12-28 with [`count_facts.py`](https://github.com/jackal998/photo-manager/blob/claude/dazzling-bardeen-bc5ws0/docs/library/count_facts.py), on a full scan of 40,241 files (31,072 different contents):

| | Number | With a date | With a place |
|---|---|---|---|
| Photos | 27,024 | 24,164 (89%) | 8,304 (31%) |
| Videos | 4,048 | 4,031 (100%) | 2,877 (71%) |

- The rule was: names of places belong in the first version when at least 3 of 10 photos have a place.
  With 31% they do. That is close, and copies that differ in their bytes are counted more than once. With
  the videos it is 36%.
- 2,860 photos have no date in the list, so the timeline needs a part for them.

After the trial is approved: traces per second, with and without a graphics card, and the score of each
model on the clues. 31,000 photos and videos make about 200,000 traces. At 8 per second that takes 7 hours,
one night. Much slower than that is too slow, and then the whole pictures come first (about an hour) and
the parts follow.
