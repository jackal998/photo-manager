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
python -m scripts.library_trial page
```

`read` takes the list of a scan (each content comes once, with its date) or a folder. It can be stopped with
Ctrl+C at any time; the same command goes on where it was. The order is mixed, so an hour of reading is
already a fair sample of the whole library, and the page can be tried with it. The page shows what was
there when it was started.

The whole pictures come first and need the drive. The parts come second and are made from the small
pictures, so the drive may be off by then. Parts are most of the work and brought little on the test
pictures (below), so the first try can start as soon as the whole pictures are done.

## What to do on the page

Think of something you really want to find. Begin with a topic, a vague one is fine ("experiment"), and narrow it:

- pick the direction that comes closer, as often as you like
- add a hint: a year or a span ("2012", "2012-2015", "民國101年"), what is to be seen ("white lab coat"), or a word
  from the name of a folder, such as a school
- "like this" and "not this", or "similar to this" for one photo alone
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
| Steps to get there | middle 4 or fewer | better directions, more kinds of traces |
| "whole pictures only" against "whole and parts" | parts find clearly more | leave the parts out, they are most of the work |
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

### Narrowing a wide topic

The owner said what the buttons are for: a topic such as "experiment" may mean the data, the method, the books or
the instruments, and some answers, a hint, a year or a school should lead to one lab coat of one time. The
first tests asked another question, whether all photos of the topic are found, and led to a wrong setting twice:
the first number given for the buttons counted photos that were marked already, and the weaker learning that
followed was the worst of all for this purpose.

So 86 new tasks: a wide topic is typed in Chinese (食物, 建築, 水 ...), and only one corner of it is wanted (12 photos
up to 3 of 10 of the topic). Right photos among the first 20 **not marked yet**:

| | Start | Step 1 | 2 | 3 | 4 | 5 |
|---|---|---|---|---|---|---|
| Buttons, weak learning (before) | 12% | 9% | 8% | 6% | 5% | 5% |
| Buttons, up to 2 right and 2 wrong a step | 12% | 16% | 16% | 15% | 13% | 12% |
| Picking one of 6 directions a step | 12% | 24% | 28% | 31% | 33% | 34% |
| A hint in words first, then buttons | 12% | 24% | 22% | 22% | 19% | 19% |

- Picking directions is the strongest and the only one that goes on getting better. The simulated user always
  picks the best of the six, which a real one will not always do.
- Buttons lose with time also because the photos that were found leave the count.
- What is wanted was taken from words in the descriptions, so the level is too low; the order is what counts.
- Years and folder names were not measured. They are exact, and no guess of the model: a photo of another year is
  left out, one with the word in its path comes first. Photos without a date are left out then, and the page says
  how many.
- Names of places from coordinates are not in the trial. They need the list of GeoNames, which is not agreed yet.

### From a topic to one particular thing

On the real library the owner went from motorcycles to red ones to one model, and after the first picks nothing
came closer. The same was seen with 158 photos of 30 things ([DreamBooth](https://huggingface.co/datasets/google/dreambooth),
CC BY 4.0) among the others: type 狗, 玩具, 鞋子 ..., and want one of 29 particular ones. Share of its photos among
the first 20:

| Picks | 0 | 1 | 2 | 3 | 4 | 5 |
|---|---|---|---|---|---|---|
| Directions always from the best 200 (before) | 40% | 60% | 72% | 66% | 70% | 70% |
| Directions from a smaller part after each pick | 40% | 56% | 67% | 83% | 89% | 89% |

- The third pick undid the second, because the kinds never got finer. The wide topics above stay as they were
  (32% after five picks).
- One "like this" on a right photo found all others of the same thing, also with a topic, a direction and wrong
  photos beside it. So when one right photo is in sight, that button is the shortest way.
- These things differ more than two models of a motorcycle. Whether the model sees that is not known; only the
  real library can tell.

### Raw photos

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
