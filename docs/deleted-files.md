# The record of deleted files

The app writes down every file it deletes, from the simple cleanup and from Execute. A copy that
goes can be the only one with a good name, or in a folder that says where a photo was taken. The
list of a scan is replaced by the next scan, so it cannot keep this. The record is meant to be read
by other programs, for example to give a photo the names of all its former copies as tags.

**Where:** `history/deleted-files.jsonl` in the data folder of the app
(`%LOCALAPPDATA%\PhotoManager`). Lines are only ever added. No search, no other list, no update and
no clean-up of old logs changes or removes it. About 1 KB for each file.

**Written by:** `core/app_service/deleted_files.py`. It holds full paths, so do not publish it.

## Format, version 1

UTF-8 text, one JSON object on each line, each ended by `\n`. A line that cannot be read was cut
off by a crash or a full disk: skip it. Skip an `event` and ignore a key that you do not know; `v`
goes up when one of those below gets another meaning.

A file has a line before it goes:

```json
{"v": 1, "at": "2026-12-27T14:05:09+08:00", "event": "going", "id": "3f0c9a1b2d4e-17", "path": "D:\\旅行\\京都\\IMG_1.jpg", "bytes": 2481734, "sha256": "9f86…", "taken": "2024-04-01T10:22:31", "created": null, "modified": "2024-04-01T10:22:31", "copy": "same_photo", "stays": {"path": "D:\\Photos\\2024\\IMG_1.jpg", "sha256": "60303…"}}
```

and one after it:

```json
{"v": 1, "at": "2026-12-27T14:05:10+08:00", "event": "gone", "id": "3f0c9a1b2d4e-17"}
{"v": 1, "at": "2026-12-27T14:05:10+08:00", "event": "stayed", "id": "3f0c9a1b2d4e-18", "reason": "stopped"}
```

| Key | |
|---|---|
| `v` | version of the format |
| `at` | when the line was written, local time with its offset |
| `event` | `going`: about to be deleted. `gone`: deleted. `stayed`: not deleted after all |
| `id` | the same for both lines of one file, and never used twice |
| `path` | full path, as in the list |
| `bytes`, `sha256` | size and hash of the whole content right before it went. `sha256` is null when the file could not be read |
| `taken`, `created`, `modified` | dates as the scan read them: when the photo was taken, the date of creation in the file, the date of the file. Local time without an offset, or null |
| `copy` | `same_file`: every byte is equal to the file that stays. `same_photo`: the same picture, other data in the file. `smaller`: a smaller or converted version. Null when `stays` is |
| `stays` | path and hash of the file that stays in its place; the app has looked that it is there and has not changed since the scan. Null when it is not, when its drive does not answer, or when the app knows of none: files that were marked by hand in the full window often have none |
| `reason` | why it stayed: a word or a sentence, for people |

- Up to 50 files are written down together before the first of them goes, and the disk confirms the
  lines before any file goes. When that fails, the file stays.
- A file that changes between its line and its turn gets `stayed` with the reason `changed`, and
  then a new `going` with another `id`.
- A `going` without `gone` or `stayed` means that the app or the computer stopped in between, or that
  an error ended the run. The file may be there or not: look.
- `gone` says what happened then. The user may have put the file back from the Recycle Bin since.

## The file that is there now

A file that stays today can go later, as a copy of a third one. Then the record has a later `going`
and `gone` for it, with its own `stays`. So, starting with the last line of a file:

1. Is there a file at `stays.path`? Then this is it.
2. If not, look for a later file that is `gone`, has the `sha256` of `stays` and a `stays` of its own,
   and go on with that one at step 1. "Later" matters: without it, two equal files lead to each other.
3. If there is none, the file was moved, renamed or deleted without the app. Its hash still tells it
   from all others.
