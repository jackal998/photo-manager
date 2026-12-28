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

Type clues as they come to mind, at least 20, vague ones too. For each: press "like this" on right photos
and "not this" on wrong ones, and see whether the rest follows. Then:

```bash
python -m scripts.library_trial judge
```

It prints numbers only, no clue and no name, so its output can be shared.

## What decides

| Number | Good enough | If not |
|---|---|---|
| Clues with a right photo in the first 20 | 8 of 10 | try the larger model |
| "whole pictures only" against "whole and parts" | parts find clearly more | leave the parts out, they are most of the work |
| After 5 answers, share of the other right photos in the first 100 | 8 of 10 | learn from the part that was meant, not from the whole picture |
| Traces a second | 8 or more | use the graphics card, or whole pictures only |

A clue counts only when a right photo was seen and marked. A clue that found nothing must be counted by
hand, because the program cannot know what it missed: `clues typed` minus `with at least one right photo`.

## What it did on free pictures (2026-12-28)

3,554 photos of [Crossmodal-3600](https://google.github.io/crossmodal-3600/) (CC BY 4.0), which people described
in many languages. This is no proof for a real library: those are single photos from the web, without
series, screenshots or private things.

| Question | Result |
|---|---|
| A description by a person, find that one photo of 3,554 (1,000 tries) | in the first 20: Chinese 72%, English 91% |
| 30 short clues, right photos in the first 20 | Traditional Chinese 59%, Simplified 55%, the same words in English 73% |
| Clues that Chinese loses | 重機 0 of 14, but "motorcycle" 11; 工地 3 against 12; 招牌 4 against 14 |
| Three rounds of up to 3 "like this" and 3 "not this", simulated: right photos in the first 60 | from 59% to 75% |
| When no right photo is in sight (重機) | the answers do not help, only other words do |
| Parts beside the whole, on 1,017 photos | about 2 points more in the first 20 in Chinese, under 1 in English |
| Framing the clue as "a photo of ..." in Chinese | worse, so it is not done |
| Speed on 4 cores of a cloud computer | 10 traces a second; a search 0.05 to 0.1 s |

The right photos of the short clues were taken from words in the English descriptions, so a right photo whose
description does not say the word counts as wrong. The comparison between languages is fair, the level is
too low.

**What follows from it.** The pictures are understood; the weak side is the understanding of Chinese. Only the
half of the model that reads the sentence has to get better, and then no photo must be read again if it
belongs to the same model. To be tried first: the same half in full size (1.1 GB in place of 0.3 GB), because
the small form may have lost rare words. That download is not agreed yet.
