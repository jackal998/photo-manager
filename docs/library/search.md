# The search by words

State on 2027-01-02: in the code are the model and how it comes, looking at the photos in the background, moments of videos,
reading the letters in the photos in the background, finding, and the screen. What the screen does is described in [the feature list](../features/web-ui.md#web--find-photos-by-words).
Browsing works without all of this.

![What was found for "a sailing boat by the sea" (drawn pictures)](search-found.png)

![The round after two were picked and one was refused (drawn pictures)](search-again.png)

## The model

One model puts pictures and sentences into the same space, so a sentence finds the pictures that it fits. It is SigLIP 2 in
its base size (Google, Apache 2.0), and it runs on the processor of the user's computer.

| File | Size | For |
|---|---|---|
| `vision_model_q4.onnx` | 63 MB | looking at a photo |
| `tokenizer.json` | 34 MB | cutting a sentence into pieces |
| `text_model.onnx` | 1,129 MB | understanding a sentence |

- **It does not come with the app.** The app fetches it from Hugging Face once, when the user wants to search, and tells the
  size before. Nothing about the library is sent. `infrastructure/model_files.py` fixes the version and the SHA-256 of each
  file. A cut line or a closed app goes on from where it was. It stops before less than 3 GB are left on the disk.
- **It lies in** `search-model` in the folder of the app's own data. When it is deleted, it can be fetched again. Windows deletes no file
  that is in use, and the sentence half is in use from the time the photos are shown until 15 minutes after the last search.
- **Memory:** the numbers of the text half stay in its file, and the system reads them from there (`infrastructure/onnx_numbers.py`).
  It needs 40 MB of its own in place of 690, and is loaded in 0.1 s in place of 0.7. What it computes differs by less than a millionth.
  Measured on Linux. Whether Windows leaves them in the file as well is not checked yet; if it does not, it is about 350 MB.
- **Nothing is reported.** As it is published, `onnxruntime` tells Microsoft a number for the computer, its system, processor and
  memory, and the name of the program, as soon as it is loaded. `infrastructure/quiet_onnxruntime.py` turns that off before,
  with the switch that the package offers for it, and is the only place that loads it. Two tests watch over both.
- **Two packages** are new: `onnxruntime` (MIT) computes, `tokenizers` (Apache 2.0) cuts sentences. `tokenizers` asks for
  `huggingface_hub`, which the app does not use and the release leaves out.

### Why the large text half

There is a form of the text half of 283 MB. Both looked for the same public photos (4,454, clues that people wrote). The
number is how often a right photo is among the first 24:

| Clue | 283 MB | 1,129 MB |
|---|---|---|
| A whole sentence in Chinese | 75.0% | 88.2% |
| A whole sentence in English | 93.0% | 93.8% |
| One word that a person wrote | 18.3% | 20.7% |
| Two words | 38.7% | 44.3% |
| Four words | 61.3% | 69.7% |

A search takes about 125 ms with it in place of 70 ms, both on one core. The owner decided for the large one: what it
finds counts more than the space (2027-01-02).

## Looking at the photos

`core/app_service/library_traces.py` looks at every photo once and keeps what the model saw: 768 numbers, called a trace, for the
picture as a whole and for each of five parts of it, and how much of the picture has which colour. A trace is no
picture, and none can be made from it.

A video is known by three moments of it, at 10, 50 and 90 percent of its length, and until they are there by its first picture. They
are made from the videos themselves, after all small pictures and only while the search is on (`core/app_service/library_pictures.py`),
and are kept beside the small pictures: about 100 KB for a video. Six made-up films that begin in black were not found at all
by what they show later, and with their moments all six were among the first five of 46. It takes 0.3 s for a
4K video on a fast disk: of one longer than a minute, each moment is the nearest whole picture before it, so that nothing between
has to be decoded. When files are deleted and when the app closes, a video that is being read for this is let go
within a tenth of a second, and read again later. When a moment cannot be had, the others are used, and the video is tried again
after three days. What comes then is looked at too.

- **It opens no photo.** It looks at the small pictures and moments that are there already. So it works with the NAS switched off, and
  no file can be kept from being deleted by it.
- **In two rounds, the newest first:** all photos as a whole, so that everything can be found soon; then their parts, which
  take five times as long and find what is small in a picture.
- **It stands back:** at the lowest priority of Windows, one picture on each core but one, and not while a scan runs or small
  pictures are made. It can be paused, and after a restart it goes on where it was.
  While it waits, it gives back the memory of the model.
- **The traces lie in** `traces.sqlite` beside the library: about 9 KB for a photo, 290 MB for 31,000. They are known by the
  SHA-256 of the file, like the small pictures. Those of photos that are gone are removed, and those of another model are not used.
  When the file is deleted or damaged, all of it is made again.
- **A small picture that cannot be opened** is left out, and each round tries it again. A model that cannot be loaded is no fault
  of the pictures: everything waits and is tried again after five minutes.

Measured on 2027-01-02 in the cloud with 31,000 made-up photos on four cores, without the priority of Windows: a jump to another
year takes 80 to 110 ms without it, and 95 to 155 ms while it looks.

`GET /api/search/state` tells how far all is, `POST /api/search/start` switches it on, `POST /api/search/pause/{true|false}` pauses
the download and the looking. It is on from the moment the folder `search-model` is there.

## Reading the letters

What is written on a sign or in a document is kept as text: `core/app_service/library_letters.py` says which photos are still to be
read, `core/app_service/library_pictures.py` opens them, `infrastructure/letter_model.py` reads, `infrastructure/letters.py` keeps.

- **The model** is PP-OCRv5 in its small form (PaddlePaddle, Apache 2.0), for Traditional and Simplified Chinese, English and Japanese.
  It is three files, 21.5 MB together, fetched from Hugging Face after the user switched the search on, with a fixed version and SHA-256.
  They are fetched apart from the search model: when they cannot be had, everything else of the search works, and they are
  asked for again after the next scan or start.
- **The originals are opened once more,** and only read. In the small pictures of 512 px only a third of the letters is found, so
  each photo is read with a longest side of 960 px. A video is read from its moments, so its file is not opened for this.
- **The order** is: small pictures, every photo as a whole, the letters of the photos, the moments of videos and the letters in them, then the parts of the photos. Letters and
  moments bring more than parts do, and a slow video holds up no photo. New photos come before the letters of old ones.
- **It stands back** as all work here does, and waits during a scan, a deletion, a pause, and while the page needs a picture. An original
  is held only while it is opened, not while it is read for letters.
- **How long:** 2.9 photos a second on the owner's computer with 6 cores (3,081 photos in 18 minutes), so about 2.5 hours for 25,000. It goes on after a restart; at most 64
  photos are read again.
- **Memory:** about 600 MB for the reader alone with three at once (the whole app and its helpers were at 1.4 GB on the owner's computer), given back at the end. It was 1 GB before the model was told not to keep memory for
  each length of a line; that did not make it slower.
- The text lies in `letters.sqlite` beside the library and stays on the computer. It can be made again, so it is in no copy.

On 80 public pictures with 694 lines the app read the same as the trial, letter by letter.

## Finding

`core/app_service/search_find.py` takes what was typed and picked, `core/app_service/search_rank.py` puts all photos in order.
No photo is cut off: the best come first, and who scrolls comes to the last. There is no list of categories.

- **The words** are compared with the picture as a whole and with its best part, half and half. Several lines are one sentence.
  Words in the name of a folder or a file count as well, unless most files have them.
- **Letters in the photos** (`search_letters.py`): a photo gains only by words that are written in it, and no photo loses by them. A word gains the more, the
  fewer photos have it and the larger its part of all that is written there, so a name on a sign counts for much and one word
  in a page of text for little. When several of the typed words are in the same page, the page counts again, for half at
  most. Chinese words are compared by every two signs that stand together, so one misread sign does no harm, and 臺 and 台 are the same.
  Words in Latin letters of fewer than five signs have to stand alone. Texts that are read while somebody searches are taken in like new photos.
  A name that is taken as a place (see below) is not looked for in the letters.
- **Picked photos** say what is meant better than words do. What they share, and few other photos have, counts; together never
  more than twice as much as a sentence, so that a word which is added later is still heard. "Not this" counts half, and takes those
  away that look nearly the same.
- **Time** is read by rules (`search_when.py`) and not guessed from the picture: 2015, 去年, 3 days ago, in May. "Around 2015"
  only prefers it. "Recent" means the last times that this happened, not a number of days. Of two times that exclude each other
  any will do (去年和今年), and two that can be true together both have to be (May, 2015), also on two lines. Months that are joined
  share the year before or behind them (3-5月、7-9月 2015), and 1月到昨天 begins with the last January. 11月到2月 2015 brings both
  winters. A year that is chosen from the list beside the field has to be true as well, unless the user is not sure of the time. Chinese has no space
  between words, so short words of time count only where a word can begin: 日本周遊 is not this week, and the 約 in 紐約 is no
  "about". The price is that 上週四川菜 reads as last Thursday and that 台北上週 without a space is not understood as a time, while 台北 上週 is. Chinese
  numerals of months (五月) are not read. Where a clue can mean more or less, it is read as more: 去年和今年5月 is all of last year and May of this one.
- **Places** come from the coordinates of the photos. A place that is spoken of as a place binds: who asks for
  日本, 日本的風景, 日本旅行 or 日本海邊 gets no photo that is known to be from Taiwan, also when there is none from Japan, and not in
  the row beside the picked ones either. In 日本料理 or 日本神社 it is a kind of thing: those from Japan come first, those from
  elsewhere later, and the page offers to keep to Japan. Joined places bind together or not at all: both in 去日本和韓國玩, none in
  日本和韓國料理. Photos of which nobody knows the place come after those that are surely from there, and are marked. A photo without a
  coordinate gets the place from those before and after it. The list of places (`infrastructure/places.npz`, 4.6 MB, made from
  [GeoNames](https://www.geonames.org), CC BY 4.0, by `scripts/build_places.py`) works without a network. Korea is both countries: a name that two countries
  share as halves stands for either. It has no sights such as 富士山.
- **Around the same time:** up to 12 photos from two hours before or after the picked ones stand in a row of their own.

The rules and every number in them come from the search trial (`docs/library/trial.md` on the branch `claude/dazzling-bardeen-bc5ws0`),
which the owner used on the real library. They were set on random sets of public photos that people had described, and checked on others.
On 263 random questions with public photos the first 24 of the app and of the trial were the same to 99%. What the trial
also has and the app does not: it knows slang words.

**What the letters bring** (four random draws of 4,454 public photos, 1,144 of them with letters; a right photo is among the first 24):

| | Without letters | As in the trial | As in the app |
|---|---|---|---|
| What a picture shows (1,200 clues) | 54% | 47% | 52% |
| The same, of pictures with letters in them (764) | 51% | 45% | 50% |
| With one word that is written in it (744) | 60% | 92% | 88% |
| Two words that are written in it (1,198) | 7% | 90% | 90% |

On the owner's real photos, with clues drawn afresh, a right photo is among the first 24 (the wanted photos and 3,000 others were
read by the app, the rest still had the texts of the trial):

| | Trial page | Without letters | This |
|---|---|---|---|
| Pictures of text (20 and 13 clues) | 50%, 77% | 30%, 54% | 50%, 77% |
| What a picture shows (84 and 96 clues) | 29%, 29% | 33%, 32% | 32%, 30% |

The trial counted a word of the clue in a page of text for half even when nothing else of the clue was there, and that pushed scenes down.

**What looking at the parts brings** (4,752 questions, 1,179 public photos, all with their parts; a right photo is among the first):

| | Whole pictures only | With the best part, half and half |
|---|---|---|
| 6 | 65.9% | 67.0% |
| 24 | 79.6% | 80.5% |
| The next 20 after some picks: so many of them fit (600 tries) | 28.5% | 30.0% |

Little, but more than chance. It costs nobody time, for it is done in the background once everything can be found.

**Photos that are added** while somebody scrolls come with the next question: those for the same one are taken from the same order.

**One thread for numpy.** `app/__init__.py` sets it before numpy is loaded. With more, its library (OpenBLAS 0.3.31, numpy 2.4.6)
ended or stopped the whole program on Windows as soon as two threads computed something large at the same time, and a lock around
the large one was not enough: 12 of 12 tries of 30 seconds failed, 15 of 15 went well with one thread. Answers and scans take as long as before.

**Time and memory,** 31,000 made-up photos with all their parts, on four cores with Linux: 50 to 60 ms for an answer, and about
60 ms more for a new sentence. Everything is read 3 s after the photos are shown, or at once when somebody opens the search before that. This takes about 2 s, and 3 s when nothing of it is in the memory of the system yet: the photos and the model at the same time, and one sentence is computed, for only that brings the numbers from the disk. The app then has about 800 MB of memory of its
own: 300 MB are what is compared, 270 MB the file that cuts sentences into pieces, and the rest is left over from reading and
not returned by Linux. While it is read again because photos were added, it is up to 1.3 GB for a moment. 15 minutes after the last
question all of it is given up. The letters of 14,000 photos (1.5 million signs, made up) add 0.2 to 0.4 s to the reading, and 1 to 6 ms to an answer, 15 ms for a long sentence without spaces. Linux takes back only a part of that at once; Windows is not measured yet.
