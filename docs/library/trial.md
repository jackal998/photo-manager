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

Type clues as they come to mind, at least 20, vague ones too. For each, look at the first 20 photos. Is a right
one there? Press "like this" on it, once is enough, and go to the next clue. None there? Count it as not
found and go on; more answers do not help then. For two or three clues, mark more and see whether new
right ones keep coming. Then:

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
| "Like this" and "not this", simulated | see below |
| When no right photo is in sight (重機) | the answers do not help, only other words do |
| Parts beside the whole, on 1,017 photos | about 2 points more in the first 20 in Chinese, under 1 in English |
| Framing the clue as "a photo of ..." in Chinese | worse, so it is not done |
| Speed on 4 cores of a cloud computer | 10 traces a second; a search 0.05 to 0.1 s |

The right photos of the short clues were taken from words in the English descriptions, so a right photo whose
description does not say the word counts as wrong. The comparison between languages is fair, the level is
too low.

### Learning from the answers

The first version of the page learned too hard. The number written here then, from 59% to 75%, counted the
photos that had been marked already, and the owner saw the truth on their own photos: the results did not get
better. Measured again on what a person sees, the first 20 photos that are **not marked yet**, with up to 3
right and 3 wrong ones marked in each round:

| Right ones among the first 20 not marked | Before | Round 1 | 2 | 3 | 4 | 5 |
|---|---|---|---|---|---|---|
| 45 English clues, first version | 60% | 52% | 54% | 55% | 54% | 54% |
| 45 English clues, now | 60% | 61% | 62% | 62% | 61% | 58% |
| 15 Chinese clues, first version | 79% | 78% | 82% | 81% | 81% | 81% |
| 15 Chinese clues, now | 79% | 85% | 83% | 82% | 82% | 80% |

- Three photos say more about their own background than about what was meant. They now only lean on the
  sentence, and a refused photo pushes away only what looks much like it.
- The gain is small. It is mostly that the results stay good while the easy ones are used up. "Everything
  of one kind by a few answers" is **not** reached with this model and whole pictures.
- Marked photos leave the grid, so each answer shows something new.
- "Similar to this" searches with one photo and no sentence: 27% to 47% of the first 20 are of the same kind,
  where chance gives 4%.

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
