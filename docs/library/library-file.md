# The library file

What the app knows of every photo and video, kept from one scan to the next. The list of a scan is replaced
by the next one and knows a file by its path; the library is never replaced, and gives each photo a number that stays.

**Where:** the folder `library` in the data folder of the app (`%LOCALAPPDATA%\PhotoManager`), on the disk of
this computer. It holds paths, dates and places, so do not publish it. Nothing in it is ever sent anywhere.

| File | What | Can it be made again |
|---|---|---|
| `library.sqlite` | photos, their files, and the names people gave them. About 30 MB for 40,000 files | from a copy, and the names from `said.jsonl` |
| `said.jsonl` | what people said, one line each. Lines are only ever added | no. This is the one to keep |
| `copies/library-2027-01-02.sqlite` | a copy of each day on which the library changed, looked through when it was made. The newest five stay, and of the six months before them the newest one each | yes |
| `pictures.sqlite` | the small pictures, 512 pixels on the long side. About 36 KB each, 1.1 GB for 31,000 | yes, from the photos |
| `damaged.sqlite` | the last library that could not be read, if there ever was one | |

**Written by:** `infrastructure/library.py`. **Filled by:** every normal scan, `core/app_service/library_fill.py`. It
takes over what the scan has read and opens no photo. When that fails, the scan goes on and the next one fills it.

## One picture is one photo

Files with the same bytes, or with the same fingerprint of the picture (`scanner/picture_digest.py`, for videos
`scanner/movie_digest.py`), are one photo. A rating, a date or a keyword that another program wrote into a copy does not
matter. A picture that only looks the same is another photo.

Which number a file gets, in this order:

1. It has not changed: the photo it had.
2. A photo showed this content, or this picture, last: that photo. This is a moved, renamed or restored file.
3. Its picture was changed at its place and the date taken is the same: the photo it had. This is an edit.
4. A photo showed this picture once, before an edit: that photo.
5. A new number.

Rules 2 to 4 never give a number to a file while a file with another picture holds it. So two
pictures that differ are never one photo: when the picture as it was before an edit turns up again, it is a photo of its own.

A number is not given to another photo later. Only when the library and all its copies are lost does counting start
again, and then the photos in `said.jsonl` get the numbers they had.

One folder that is scanned under two names, as a drive letter and as the name of the network drive, is one folder.

## Gone, or out of reach

A file counts as gone only when its folder was looked at and it is not in it, and the scanned folder itself answers and is
not empty. So neither a NAS that is switched off nor the empty place of a stick that is scanned makes a photo disappear, and a file
that could not be read is still there. A photo without any file is not shown, and keeps its number and its names: when
the file comes back, so do they. Another stick under the letter of the first one does make the photos of the first one
disappear, until that one is scanned again.

## Small pictures

`pictures.sqlite` (`infrastructure/made_pictures.py`) knows a picture by the SHA-256 of the file it was made from, so it
outlives a moved file and a library that was made again. A scan puts in those it had to make anyway.
`core/app_service/library_pictures.py` makes the others in the background: the newest first, two at a time, at the
lowest priority of Windows, not while a scan runs or files are deleted (Windows refuses to delete a file that is being
read), and not while the page waits for a picture, nor in the second after that. It can be paused, and after a restart it goes on where it was. A drive is asked once whether it is there, and its
photos wait when it is not. What could not be read is tried again after five minutes, then less and less often, and at
once when a drive is back. It stops while less than
3 GB are free on the disk. What nobody here can make a picture of is tried again after three days. The
pictures of photos that are gone are removed at the next start or scan.

The page asks for the photos in view first, then for the videos in view, and only then for the rows above and below
(`frontend/src/lib/library/turns.ts`). A browser asks for six at a time, and one large video or a file on a slow drive can
take seconds, so those nobody sees would hold up the others.

When a file was changed since the scan and no other copy is as it was, its photo shows what the file holds now, and the browser is told not to keep that
(`Cache-Control: no-store`): it keeps only a picture that is the one of the version in its address.

Known and left: while very many pictures are removed at once (15,000 take about 20 s), none can be read. And after a
drive has woken up late, those in view can take up to 30 s to appear.
A file that was changed since the scan is read again each time it comes into view, until the next scan
(in the background it is not read at all). And a photo
that somebody looks at in large, or a video that plays, can still keep its file from being deleted: it stays, and the
clearing says that it is in use.

## The screen of all photos

![All photos, by day (drawn pictures)](all-photos.png)

`GET /api/library/photos` gives the whole library in one answer, about 25 bytes a photo: number, shape and version. So the
page knows its full height at once and only builds the rows in view. The server makes this answer when it starts and keeps it until
something changes. A photo is asked for by its number (`/api/library/photo/{number}/small`, `/large`, `/video`), never by a path.

Measured on 2027-01-02 in the cloud with 31,000 made-up photos, four cores, no graphics card, window of 1440 x 900:

| | |
|---|---|
| Page opened until all photos in view are there | 0.20 to 0.27 s |
| Scrolling, from picture to picture of the screen | 16.5 ms in the middle, 20 to 24 ms for the slowest 5 %, no empty screen |
| Jump to another year | 0.13 s |
| A photo opened | 0.09 s |

## Tables

`photo`: what is shown of it, taken from its file with the oldest date. `taken` is local time at the
place, as on the clock of a camera. Most videos hold UTC: then the offset a phone noted is used, and without one the
zone of this computer. A camera that writes its own local time into a field meant for UTC is shown some hours off.
`file`: one row for each path that is there. `known`: every content a photo ever had. `label`: what people said, and when;
`is_so` 0 means that a person took it away. `about.changes` goes up with every change. `about.said`: so many bytes of `said.jsonl`
are in here. Whoever opens the library puts in what comes after them: the app stopped in between, or this is a copy. `user_version` is the version of the format: a library of a newer
version is not touched.

## `said.jsonl`, version 1

UTF-8 text, one JSON object on each line. Skip a line that cannot be read, an `event` and a key that you do not know.

```json
{"v": 1, "at": "2027-01-02T14:05:09.120+08:00", "event": "label", "photo": 1204, "contents": ["9f86…", "60303…"], "said": "Mochi", "is_so": true}
```

`contents` are the SHA-256 and the fingerprints that belonged to the photo at that time: without the library, find the photo by
these. The newest `at` about one photo and one `said` counts.

Two more events are written by a scan, and only for photos that have names: `contents`, when such a photo was edited, and
`joined`, when two photos turned out to be one picture (`photo` became `into`). When the file is missing, it is written again from the library.
