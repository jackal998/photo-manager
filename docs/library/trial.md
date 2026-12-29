# The search trial

Before any screen is built: does a search by content work on the real library, in Traditional Chinese?
The trial lives in `scripts/library_trial/`. It is no part of the app and changes nothing in it.

## What it does with the photos

- Originals are opened for reading only. Nothing is written beside them.
- Everything it makes is in one folder, `library-trial` in the data folder of the app: about 40 KB for each
  photo, and the model. Deleting that folder removes the trial.
- Nothing leaves the computer. Only the download of the model uses the network.
- The page answers this computer only.
- What was typed and marked is in `answers.jsonl` in that folder. It is private and stays there.

## How to run it

From the folder of the project, with the Python environment of the project:

```bash
python -m pip install -r scripts/library_trial/requirements.txt
```

```bash
python -m scripts.library_trial model
```

```bash
python -m scripts.library_trial read PATH-OF-THE-LIST
```

```bash
python -m scripts.library_trial places PATH-OF-THE-LIST
```

```bash
python -m scripts.library_trial page
```

```bash
python -m scripts.library_trial letters
```

`letters` reads what is written in the small pictures, so the drive may be off. The first time it downloads the model
(21 MB, PP-OCRv5 small, by PaddlePaddle, Apache 2.0). If the drive is there, it ends with a comparison on 200 photos: how
many letters it finds in the small picture and in the original. With `--originals` it then reads the originals too, those with
letters in the small picture first; that needs the drive, can be stopped with Ctrl+C, and goes on where it was. `places` reads where photos and videos were taken, from the heads of the files that have it. It needs the drive, and
prints how often the place of a photo without one is told rightly by the photos around it. `read` takes the list of a scan (each content comes once, with its date) or a folder. It can be stopped with
Ctrl+C at any time; the same command goes on where it was. The order is mixed, so an hour of reading is
already a fair sample of the whole library, and the page can be tried with it. The page shows what was
there when it was started.

The whole pictures come first and need the drive. The parts come second and are made from the small
pictures, so the drive may be off by then. Parts are most of the work and brought little on the test
pictures (below), so the first try can start as soon as the whole pictures are done.

## What to do on the page

Think of something you really want to find. Begin with a topic, a vague one is fine ("experiment"), and narrow it:

- "right, this kind" on a photo that is what you want
- "nearest" when none is right: say which comes closest, as often as you like; every answer leads nearer
- "not this", or "similar to this" for one photo alone
- add a hint: a time ("2012", "2012-2015", "民國101年", "去年", "最近"), what is to be seen ("white lab coat"), or a word
  from the name of a folder, such as a school
- open a photo and go on to the same day, month or year

Every condition is shown and can be taken out again. Then press "found it" or "not found, give up"; that is
noted with the number of steps. After 20 topics:

```bash
python -m scripts.library_trial judge
```

It prints numbers only, no clue and no name, so its output can be shared.

## What decides

| Number | Good enough | If not |
|---|---|---|
| Topics where the user found it | 8 of 10 | try the larger model |
| Steps to get there | middle 4 or fewer | more kinds of traces |
| "whole pictures only" against "whole and parts" | parts find clearly more | leave the parts out, they are most of the work |
| Letters in the originals against the small pictures | less than twice as many | read the originals too |
| Traces a second | 8 or more | use the graphics card, or whole pictures only |

## What it did on free pictures (2026-12-28)

3,554 photos of [Crossmodal-3600](https://google.github.io/crossmodal-3600/) (CC BY 4.0), which people described
in many languages. This is no proof for a real library: those are single photos from the web, without
series, screenshots or private things.

| Question | Result |
|---|---|
| A description by a person, find that one photo of 3,554 (1,000 tries) | in the first 20: Chinese 72%, English 91% |
| 30 short clues, right photos in the first 20 | Traditional Chinese 59%, Simplified 55%, the same words in English 73% |
| Clues that Chinese loses | 重機 0 of 14, but "motorcycle" 11; 工地 3 against 12; 招牌 4 against 14 |
| "Like this" and "not this", simulated | see below |
| When no right photo is in sight (重機) | the answers do not help, only other words do |
| Parts beside the whole, on 1,017 photos | about 2 points more in the first 20 in Chinese, under 1 in English |
| Framing the clue as "a photo of ..." in Chinese | worse, so it is not done |
| Speed on 4 cores of a cloud computer | 10 traces a second; a search 0.05 to 0.1 s |

The right photos of the short clues were taken from words in the English descriptions, so a right photo whose
description does not say the word counts as wrong. The comparison between languages is fair, the level is
too low.

### How the answers work, and how a change is judged

Three times the search was changed after one remark of the owner and tested on tasks made for that remark. Each
time those tasks got better. On random tasks the last of these changes made no difference at all (47% before and
after). So changes are now judged by `simulate.py`, on tasks nobody chooses:

- **Random sets.** Photos that people described alike in 36 languages, 4 to 60 of them, or that share two random
  words. The model that is tested has no part in this.
- **Words of people.** The topic typed is a word that Chinese descriptions of these photos use, often a poor one.
- **A user who errs.** Sees 20 photos, takes a wrong one for a right one in 1 of 10, and slips when saying which is nearest.
- **Two halves.** Numbers are set on one half. The other is looked at once, when the change is finished.

```bash
python -m scripts.library_trial.simulate FOLDER captions.jsonl
```

What limited the search was not how strongly it learned. One right photo as an example brings 41% of the others
into the first 20, half of the set only 57%, and the descriptions of people themselves reach 60%. But in 4 of 10
tasks no right photo ever came into sight, and the page had no answer for that. So:

- **One rule for everything** in place of a weight for each button: every photo has a chance of being the wanted
  one, and each word or answer changes it by how likely the user would have said that if it were. A later answer
  cannot undo an earlier one.
- **"Nearest"** can be said when nothing is right. It replaces the six directions, which did less (51%).

Right photos in the first 20, on 400 sets that nothing was set on, with the same user for both:

| Steps | 0 | 1 | 2 | 3 | 4 | 5 | Under a quarter at the end |
|---|---|---|---|---|---|---|---|
| Before | 17% | 28% | 35% | 40% | 44% | 47% | 40% of the sets |
| Now | 17% | 28% | 39% | 47% | 53% | 59% | 17% of the sets |

- It holds for each kind of set (described alike 49 to 59, two words 26 to 35, 30 particular things 69 to 92) and
  each size, and when the user slips four times as much (41 against 55, on the first half).
- Changing the numbers in the rule by a third to a half moves the result by about 3 points, so it does not hang on them.
- "Not this" made no difference. It stays because it takes the photo away.
- What this cannot show: series, screenshots, documents, and names of people or places. The photos are single
  ones from the web, and there are 3,700, not a whole library.

### Time, places and words the model does not know

Five clues of the owner failed on the real library: 和歌山, 四缸, 萬博, 最近的聚餐, 住日本. They are not five faults but
three kinds of facts that were all left to the look of a picture. Each was tested on random clues, not on these:

| Kind | Test | Result |
|---|---|---|
| Time ("recent", "last year", "3 days ago", "in May") | "recent" with 400 words nothing was set on; wanted are the last one to three days with that thing | 15% of them in the first 20 before, 30% now |
| Places with a topic | 200 random pairs of a country and a word nothing was set on | the sentence as a whole finds 21%, and 27% of the first 20 are from that country; with the place known for 35% of the photos 32% and 99%, for 70% 51% and 100% |
| Words | the same clue in plain words | 萬博 is not understood, 世界博覽會 at once; 住日本 is not, 日本的飯店房間 is |

- **Time is done** (`when.py`). It is a small closed part of language, so it is read by rules. "Recent" is no number of
  days: a photo loses by the number of newer days that have a fitting photo.
- **Places are done** (`places.py`). Scenery of Japan may bring a photo of an unknown place that looks like Japan, but
  never one that is known to be from Taiwan:
  - The country, region and town come from the coordinate. Without one, a photo two hours away at most tells the place, or one
    before and one after within a day, as far as those two agree.
  - Photos known to be from elsewhere are left out. Those of an unknown place come after the known ones and are marked.
  - A name binds when it is a large place, spoken of as a place (日本的風景, 住日本, alone), and photos are from there.
    In 日本料理 it only puts photos from there first. 萬博 is also a region of Angola and stays a word.
    The page shows the place, and one click changes between the two.
  - On the real library 11,180 of 31,065 photos and videos have a coordinate, and 1,300 more get a place from the photos around
    them. Tried on photos whose place was hidden: 81% get a country, and of those the country is right for 100% and the
    region for 93%. The rule stays as it is. For the other 60% nobody knows the place.
  - The list of names (`places.xz`, 3.5 MB: 52,000 areas, 238,000 towns, in Chinese, Japanese and English) is made by
    `build_places.py` from [GeoNames](https://www.geonames.org), CC BY 4.0. Which signs are the same (臺 台, 沖 冲) is learned
    from places that are written in both ways. It has no sights such as 富士山.
- **Other meanings of a word, tried and left out.** A clue with several meanings is meant to bring all of them, and must not
  be bent into one. A small language model (Qwen3 1.7B, 1.4 GB, 3 seconds a clue) listed up to five for 55 random words,
  and they were added to the clue, which stayed. More variety (0.74 to 0.78 to 0.81), but fewer right photos (39% to 36% to 35%,
  more than chance); in place of the clue 31%. It listed parts of a thing, not meanings, and did not know 萬博. The 0.6B one is worse.
- **A line under the photos that fit, tried and left out.** A full description has fewer photos close to the best one (middle 25) than
  a word (64), and the right one is among them in 93%. But after the first answers only 2 or 3 stay above the line, with
  11% of the wanted ones. It would tell people to stop too early. The best ones come first, without a line.
- **Names and signs** (萬博, a company, a project) are often written in the picture. **Letters are read now** (`letters.py`):
  - The test is names that people wrote in Latin letters in the middle of a Chinese, Russian or Hindi description (LEGO,
    Lufthansa), 175 that nothing was set on: 62% of the wanted photos in the first 20 by the look alone, 70% with letters.
    147 ordinary words: 23% both ways, so they do not suffer.
  - A photo gains more, the fewer photos have as much of the clue in them. The one constant can be 0.05 or 0.6 with the same result.
  - The page says "written in it" on such a photo. Two ways of writing a sign (臺 台, 萬 万) count as one where the list of places
    knows them; other pairs of Traditional and Simplified do not yet.
  - The free photos have few Chinese signs. Chinese was tried on one drawn picture only: horizontal, slanted and from top to bottom, all right.
  - Small pictures lose much. On the real library, the same 200 photos: 3,791 letters in the small pictures, 10,220 in the
    originals at 960 pixels, 11,278 at 1920. That is more than the twice that was set as the limit before, so the originals are read, at 960.
    On the free photos this brings the names from 70% to 73%, ordinary words stay. Videos are read from their small pictures only.
  - A raw photo is read from the finished picture the camera keeps in it, not from the whole file.

The page has no limit any more: it sends 120 photos at once and the next ones while the user scrolls, down to the last.

### Raw photos

On the real library all 1,235 DNG of the list were read. 182 look the same as a file of another kind; the others stand
on the page by themselves. So they are neither missing nor mostly hidden behind a JPG.

They are read by the scan's own way. A raw photo that looks the same as its JPG or HEIC is shown once, and the
other is behind "more that look the same"; the page now shows the kind of every file. `count` tells for each kind how many
are in the list, were read, could not be read, and look the same as a file of another kind:

```bash
python -m scripts.library_trial count path/to/list.sqlite
```

### The text half in full size

The half that reads the sentence comes in a small form (0.3 GB) and in full size (1.1 GB). Same photos, same
traces, only that half exchanged:

| | Small | Full |
|---|---|---|
| A description in Chinese, that one photo is in the first 20 (500 tries) | 73% | 85% |
| A description in English | 89% | 90% |
| 30 short clues, Traditional Chinese | 59% | 60% |
| The same in Simplified Chinese | 55% | 59% |
| The same words in English | 73% | 73% |
| One sentence | 33 ms | 84 ms |

- The small form did damage Chinese: whole sentences gain 12 points.
- Short clues gain almost nothing on average. 工地 goes from 3 to 12, 招牌 from 4 to 6, but 紅色的車 falls from
  9 to 3, and 重機 stays at 0. That is the model itself, not its size.

**What follows from it.** The pictures are understood; the weak side is short clues in Chinese. The full size is
worth having, `python -m scripts.library_trial model --full` fetches it, and no photo has to be read again.
The page uses it when it is there. If the real clues still fail, the next step is the second model of
[plan.md](plan.md), which needs every photo's traces made again.
