# The search trial

Before any screen is built: does a search by content work on the real library, in Traditional Chinese?
The trial lives in `scripts/library_trial/`. It is no part of the app and changes nothing in it.

## What it does with the photos

- Originals are opened for reading only. Nothing is written beside them.
- Everything it makes is in one folder, `library-trial` in the data folder of the app: about 40 KB for each
  photo, and the model. Deleting that folder removes the trial.
- No photo, name or sentence leaves the computer. Only the download of the model uses the network. Until 2027-01-02 the package
  `onnxruntime` could report a number for the computer, its system and the name of the program to Microsoft; now that is turned off.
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
letters in the small picture first; that needs the drive, can be stopped with Ctrl+C, and goes on where it was. At the end, or
when it is stopped, it prints seconds a photo for opening and for finding letters, and how much the originals add, for photos with
and without letters in the small picture. If those without gain next to nothing, the rest can be left out. `places` reads where photos and videos were taken, from the heads of the files that have it. It needs the drive, and
prints how often the place of a photo without one is told rightly by the photos around it. `read` takes the list of a scan (each content comes once, with its date) or a folder. It can be stopped with
Ctrl+C at any time; the same command goes on where it was. The order is mixed, so an hour of reading is
already a fair sample of the whole library, and the page can be tried with it. The page shows what was
there when it was started.

`read` looks at whole pictures only, and that is all the page needs. `parts` looks at five parts of each picture too, from the small
pictures, so the drive may be off. On the real library that is some 9 hours for little:

| Right photos in the first 20 after four rounds (simulation, the half that numbers are set on) | No parts | 1 photo in 20 has them | All |
|---|---|---|---|
| Words, 1 in 4 picked | 63% | 64% | 65% |
| Words, 4 in 5 picked | 69% | 67% | 69% |
| Described alike, 1 in 4 picked | 58% | 56% | 57% |
| Described alike, 4 in 5 picked | 62% | 63% | 62% |
| The words alone, no pick | 53% | 53% | 56% |

So it can be left out, and a run stopped half way does no harm. Whether small things, such as a sign of a brand, need the parts, these pictures cannot tell.

## What to do on the page

Think of something you really want to find. Begin with a topic, a vague one is fine ("experiment"), and narrow it:

- Click the photos of the kind you want, as many as you like, and press the button at the bottom ("find more like these 5").
  Nothing moves before that. When none is right, click those that come closest. A photo that is not clicked means nothing.
- "Not this kind" takes a photo away, with those that look nearly the same.
- The photos you picked stay in a row at the top. The page says how many of the first 24 changed and marks the new ones.
- Add a word: a time ("2012", "2012-2015", "民國101年", "去年", "最近"), what is to be seen ("white lab coat"), or a word
  from the name of a folder, such as a school
- Open a photo and add its day, month or year, or start again with this photo only
- "One step back" undoes the last step
- "Larger" opens the original, with its date and its place on the disk; "Show the file" opens the folder. Without the drive the small picture stays.
- To find all of one thing: pick some, then "only the 2 days of the picked photos". Photos of one thing are often of the same days, also
  those that look different. If those days hold no more of it, there are no more of that visit.
- What led to picked photos is listed on the empty page, also after "found it", and can be opened again

Every condition is shown and can be taken out again. Then press "found it" or "not found"; that is
noted with the number of steps. After 20 topics:

```bash
python -m scripts.library_trial judge
```

It prints numbers only, no clue and no name, so its output can be shared.

`judge` also prints one line for each topic with picked photos, by number only: searches, words added, photos and days picked. And how
often a later pick is of a day of an earlier one, against chance. If that is far more, the days can count by themselves.

**The owner's first 13 topics (2026-12-29)**, by `judge`:

| | |
|---|---|
| Topics ended | 13, of 56 clues typed |
| Found | 12 of 13. The goal is 8 of 10, over about 20 topics |
| Steps to get there | middle 0, most 3 |
| Photos picked later that come in the first 24 | by the words alone 21%, with the earlier picks 62% (24 photos) |
| Middle place of these | 44, then 11 |
| Later picks of a day of an earlier one | 35%, by chance 0.6% (31 photos) |

Read with care: only what the page showed could be picked, and the page used the picks, so the second row of places flatters them. Most topics were left
open, which says nothing for or against. The share picked in round 1 and 2 (6% and 7%) shows no rise yet; round 2 has three clues.

**The days of the picks, tried and left out.** A photo was made to count for more when it is of a day of a picked one, the more so the fewer photos that
day has. The mark was set before looking: at least 10 points more in the first 24, with each of three settings. It did worse with all three: 54% in the first 24
against 62%, middle place 20 against 11 (13 against 15 photos of 24, so a small difference, and these records favour the order the page had). The settings do change
the order; that they gave the same numbers is chance on so few photos. The button "only the days of the picked photos" stays: there the user decides.

### Wishes noted, not begun

- **A day added to a topic** (stars, then "same day") shows the whole day with the stars first. Wanted: only the stars of that day. The
  order has no line below which a photo is no star, so this needs a rule for where to stop, or a mark on the page where it gets doubtful.
- **Names only the user knows** (a person, a pet) have to be taught once: board 5 of the drawings. The owner puts this far back.

### Jargon: what a trade or a hobby calls a thing

The owner's 小阿魯 was not found. It is no private name: Taiwanese riders call the Suzuki GSX-R150 so. Two things have to work: somebody has to know
what the word means, and the model has to see it. Tried on common jargon and nicknames of many trades, none from the owner:

| Who knows | Test | Result |
|---|---|---|
| The model that looks at pictures | 57 words; is the word nearest to its own plain description among all 57? | first for 60%, in the first three for 79%. It misses nicknames: 怪手, 大羊, 普悠瑪 |
| Qwen3 1.7B, on this computer | 32 words, "what is it?", answers read by eye | some 13 right, nearly all of them ordinary words. Of the nicknames most are wrong, and told as if certain: 怪手 a ghost, 麵包板 the crust of bread |
| A web search | 小阿魯 only | right at once |

- A small model that makes things up is worse than none. What the word may mean has to come from a source, and be shown as a choice beside the
  typed word, never in place of it.
- First to find out: does the real library give the photos for "Suzuki GSX-R150"? If not, knowing the meaning would not help.
- Then the owner decides where the knowledge comes from: a list that ships with the app, a larger model, or looking up the word alone on the web, when asked to.
- Lists that could ship with the app (what they hold: next section; the size of a full copy is not known yet):
  - Wikidata, the other names of things: CC0, no conditions. The first to try.
  - The dictionaries of Taiwan's Ministry of Education: selling is allowed, changing them is not. So a list drawn from them is doubtful.
  - Wiktionary: has tags for region and use. Taken, see "Possible meanings on the page".
  - A list of our own, written once with a large model while building and checked word by word against the web: no model on the user's computer.

#### Looked up: who knows the word, and does it help (2026-12-30)

73 general words of many trades, none sent that the owner had typed. Only the words went out, no list was downloaded.

| Source | Has the word | Notes |
|---|---|---|
| Chinese Wikipedia | 62 of 73, about 57 with the right meaning | 11 with several meanings. 大羊 is a town there; 怪手 has no page |
| Wiktionary (kaikki.org) | 47 of 73 | adds 怪手, marks words as slang or as used in Taiwan. Meanings not checked one by one. With Wikipedia: 65 of 73 |
| Wikidata | 22 of the 29 asked | gives several meanings, some useless (小白: a footballer, a duke, a writer). Stopped early, it limits requests |

Does the meaning find more photos? On the 3,554 free photos; right are those whose descriptions, written by people, name the thing. 16 of the words
have a source with an English name and at least one such photo (two kinds of train count as one):

| Searched for | Right photos in the first 24 | Words with at least one there |
|---|---|---|
| the word as typed | 32% | 40% |
| the title of its Chinese page | 46% | 60% |
| the English name of that page | 59% | 87% |
| the English name and the word together | 58% | 87% |

- With the English name 9 words get better and none worse. The gain is 28 points, between 13 and 44 if other words had been drawn, and 22 without
  the word that gains most. Both random halves say the same.
- An earlier test had only compared words with descriptions, no photos, and showed nearly no gain (79% before, 75 to 82% after). It misled: what
  counts is the photos.
- Part of the gain is the language, not the knowledge: the model reads English better than Chinese. For the user it is the same step.
- Limits: few words, 1 to 17 photos each, any train counts for a kind of train, and English names were chosen by a source, not by us. Photos of the
  other words could not be fetched, the site limits requests. It says nothing yet about the real library.
- Some words stay lost even with the right meaning (辦桌, 空拍機). There the model does not see it, and no list helps.

The dictionary measured the same way. It holds the diversity a vague word has: 小黃 is a yellow dog, an excavator, or in Taiwan a taxi. 16 words it has
with a meaning and at least one photo here (partly the same words as above, so the two tables do not compare with each other):

| Searched for | Right photos in the first 24 | Words better / worse than the word alone |
|---|---|---|
| the word as typed | 40% | |
| its first meaning alone, without asking | 54% | 6 / 2 |
| the right meaning alone | 60% | 7 / 2 |
| the right meaning and the word together | 61%, 8 to 35 points more | 6 / 0 |

Both tests are small. The next one is not.

#### Possible meanings on the page (2026-12-31)

With the owner's yes the whole Chinese dictionary (1.2 GB) was downloaded to the cloud. `build_meanings.py` makes `meanings.xz` from it: 275,000 ways
of writing a word, old and simplified signs, 2.3 MB, 19 MB of memory, under 1 ms to look a clue up. The trial needs no network for it.

- **The owner's jargon:** 小阿魯, 四缸 and 檔車 are not in it. 萬博 and 重機 are, and so is 大砲 as "camera with a telephoto lens". A dictionary knows what
  many people say, not what one circle says. For such a word the user still has to add what it is.
- **On the page:** under the clue stands what its words can mean. A click looks for that too, a second click takes it back, several may be chosen.
  Nothing is chosen for the user, and the typed word stays: it counts half beside a chosen meaning, and in names of folders and in letters it counts in full.
  As long as none is chosen, all of them help a little, see "Chinese words, helped by their English".

Words drawn by chance from all nouns of the dictionary, right are the photos whose descriptions name the meaning. Share of them in the first 24:

| | 1,000 words, first try | 546 other words, with the finished list and ranking |
|---|---|---|
| the word as typed | 21% | 21.5% |
| the right meaning chosen | 41%, word in full | 45.3%, word by half |
| all meanings chosen | 39% | 42.0% |
| better / worse than the word alone | 62% / 3% | 67% / 4% |
| words with no right photo at all | 47%, then 18% | 45%, then 16% |

- How much the word still counts was set on half of 700 words and looked at on the other half: in full 40%, by half 44%, not at all 47%. By half was
  taken, not the highest: the right photos are named in English here, which favours the English meaning, and the typed word must not be lost.
- The first words of an explanation do better than all of it (47% against 41%).
- This is no proof for jargon alone. Most of the drawn words are ordinary ones, from all regions, and the model simply reads English better.
  So it helps with ordinary words too.
- `judge` prints for how many clues a meaning was chosen.

Still open:

- Many meanings have only an English name (almost half), and some Chinese names are those of another region (鋼彈: 高達) or rare (瀑布: 跌水).
- The licence: Wiktionary's text is CC BY-SA 4.0, by a search result that quotes its page on copyright; the page itself cannot be opened from here.
  That allows sale, with the source named and the list itself passed on under the same licence. To be read in full before anything is sold.
- Naming one's own things (people, pets) comes much later.

### Changing one's mind (2026-12-31)

The owner looked for one thing in 27 searches, took 9 picked photos out again on the way, and could not pick them again. What was wrong, and what is done now:

| Fault | Now |
|---|---|
| Taking a photo out started a search at once, and the photo was gone from sight | Spread out, every picked photo can be switched between wanted, not wanted and neither. It keeps its place, and one press at the bottom finds again for all changes |
| A photo that was taken out could stay hidden for good, behind an unwanted one that looks nearly the same | It is kept in sight under "taken out", and is never hidden from the results |
| A photo folded behind a picked one counted as picked and could not be seen | Spread out shows it too, and it can be changed by itself |
| Photos ticked but not used yet were lost when the next step was a colour, a word or a day | Every step takes them along |
| Another first word meant a new topic without the picks | The first word can be left out or changed for another, and the photos stay. The topic keeps its name in the notes |

`judge` leaves out photos that the user took out in the end; before, they counted as right. Its line "the words alone" still uses the first words, also when the
user left them out later. Notes of earlier versions open as before.

Two ideas from that round, tried on free photos and not built:

- **Saying "there is nothing more".** 1,359 tries: some right photos are picked, and the rest is either in the library or taken out of it. The page
  sees only how near the next photos are. That tells the two apart badly: if it may be wrong in 5% of the cases in which more is there, it speaks up in only 12% of
  those in which nothing is left. A wrong "nothing more" makes the user stop too early, so it says nothing.
- **A choice "the same thing" beside "this kind".** 30 things with 4 to 6 photos each (158) among the 3,554: with 1 to 3 picks every other photo of the
  same thing is in the first 24, with today's ranking as with four others. A first word that does not fit disturbs only while there is a single pick (75%), and 80 unwanted
  picks do no harm. So no choice is needed for things. These photos are easy, one clear thing each and taken within a short time. A place seen from another side years
  later was not tried.

### Photos from around the same time (2026-12-31)

The owner looked for one place. The missing photos of it were close-ups that do not look like the room, so no ranking by looks brings them, but they were taken minutes
from a picked one. Of 53 later picks in 13 topics 18 were taken within two hours of an earlier one, by chance it would be 0.14% (one place is in there twice).

- Once there are picks, a row of its own shows photos from shortly before and after them: 12, the nearest to each pick first, then the second nearest to each,
  so that one long series does not take the row. What looks nearly the same counts as one. The ranking below stays as it is, for days as a bonus in the ranking did
  harm (see above), and a wrong guess here costs nothing.
- The window is two hours. It was not chosen from the owner's numbers: it is the one already used to tell the place of a photo from the photos around it. No free set
  at hand has times, so neither the window nor the 12 is tested. `judge` now prints how many of the later picks stand in the row, or would have.
- A photo of which only the day is known is left out, and so is one that the user took out before.

Every topic that was ended is in the list of earlier ones now, found or not, also without a picked photo. Before, the owner thought that those were lost. The same words
typed afresh do not wipe out what was picked for them before.

**The motorcycle by its full name (Suzuki GSX-R150): not found.** Most of the first 40 are motorcycles, so the model knows the kind, but none could be seen to be of that make. Whether
the library has such a photo is not known yet, so this does not tell whether the model can recognise a make.

### The self-test: a gate before the owner tries a version (2026-12-31)

Nearly every time the owner tried a few topics, something large had to be changed. So random photos are looked for now, from what somebody half remembers of them,
and **no version goes to the owner before it beats the version before on photos drawn anew**.

```bash
python -m scripts.library_trial draw --count 48
```

makes a folder in `library-trial/selftest`: small pictures `01.jpg` ... and `cards.json`. The draw is random, one photo of a day at most, none of an earlier draw. Somebody who
sees a picture fills in its card, as one who saw the photo years ago and not today:

| Field | |
|---|---|
| `first` | the lazy first word or two |
| `scraps` | three more things, in the order in which they come to mind. In a third of the cards one of them is wrong; `wrong` says which (1 to 3, else 0) |
| `years` | such as `2015年左右`, up to two years off; empty when nobody would know |
| `subject` | a broad subject for which somebody would collect such photos |
| `exact` | a full description, to compare with |
| `nobody` | `true` for a photo nobody would look for |

```bash
python -m scripts.library_trial cards DRAW
```

opens a page (port 8768) that shows one picture after the other with a box for the first word, three for what else comes to mind, and the year. It saves after each picture and can be closed and
opened again. One thing that comes to mind is enough; `subject` and `exact` stay empty there and are left out of the score.

```bash
python -m scripts.library_trial write DRAW
```

lets a small model on this computer write the cards (the owner's choice, 2026-12-31): Qwen3-VL-2B-Instruct, 4 bit, 1.11 GB, and its half for pictures, 445 MB, Apache 2.0, run by llama.cpp without a
graphics card, release b13465 (fingerprints: `llama-b13465-bin-win-cpu-x64.zip` 0561a1aa8ec8f4ae3417f272be7ff2b9071460ba9e2baefce8b48203cdd33be5, `llama-b13465-bin-ubuntu-x64.tar.gz`
9e3aa2bfe94f6c991dda3ad4b1f5b4b73cec563123eb9b0a67d2bd0e5012d096). The files and the unpacked llama.cpp stand in `library-trial/writer`; a model file with another SHA-256 is refused. It is given the small pictures only and no address, runs at low priority,
goes on after a stop, and prints numbers only. One wrong thing in a third of the cards and the year that is a little off are put in by dice.

**When the model may write the cards.** Set before its first answer was seen; the owner eased the first two points after the second round, see below. What the model is asked may be changed on one draw of 50 free pictures. Then it is asked once
about another draw of 100, photos and made-up documents, and that decides:

1. at least 95 of 100 cards can be used: four different short things in Traditional Chinese, a subject and a sentence;
2. at least 90 of 100 name no main thing that is not in the picture, judged by somebody who sees picture and card;
3. they are as vague as cards made from what people wrote about the same photos: for the first word, three words and all words the share in the first 24 differs by 15 points at most, on the
   version `0c67cdd`. Easier cards make the test worthless, harder ones say nothing;
4. they put two versions in the same order as the cards from people: `0c67cdd` before `7aa91a8`, better for more photos than worse, beyond chance (sign test, 5%).

The other side is measured already, on the draw of 100 (96 cards could be made): with all words the photos are in the first 24 in 40% before and 71% now, better for 63 and worse for 2;
the made-up documents 68% and 71%, better for 16 and worse for 6.

**First round: not passed** (`669d553`, 100 pictures asked once, network cut off; 11 seconds a picture on 4 cores, 3.3 GB of memory).

| | Wanted | Found | |
|---|---|---|---|
| 1 cards that can be used | 95 | 98 | passed |
| 2 cards without an invented main thing, judged by somebody who took no part | 90 | 89 | not passed |
| 3 share in the first 24, model against people, 74 photos: first word | 15 points at most | 49% against 26% | not passed |
| three words | | 77% against 55% | not passed |
| all words | | 80% against 72% | passed |
| 4 the same order of the two versions | beyond chance | better for 56, worse for 6 | passed |

Where the first word shares a sign with the main thing (34 photos) it brings 71%, else 30%, against 26% and 25% from people: the model names what the picture shows. Of the 9 invented cards 3 describe a page of
text as if it were the scene the text speaks of.

**Second round: not passed** (`30a418d`, the same line, 100 pictures drawn anew and asked once; 12 seconds a picture). Pages of text, known by the letters read in them, now get a question of their own. Of a
photo the words that share a sign with its main thing are left out, and three of up to five small things are taken by dice.

| | Wanted | First round | Second round | |
|---|---|---|---|---|
| 1 cards that can be used | 95 | 98 | 87 | not passed |
| 2 cards without an invented main thing, of 100 pictures | 90 | 89 | 84 (3 of the 87 written are invented) | not passed |
| 3 first word, model against people | 15 points at most | 49% against 26% | 23% against 30% | passed |
| three words | | 77% against 55% | 52% against 54% | passed |
| all words | | 80% against 72% | 62% against 66% | passed |
| 4 the same order of the two versions | beyond chance | 56 better, 6 worse | 49 better, 7 worse | passed |

The cards that are written are vague enough and seldom invented, but 13 were not written. In 12 of these there are foreign words or numbers in the picture, and the model copies them instead of
translating. So the pictures left out are not a random part.

**The line was eased after this result, by the owner (2027-01-01).** They were told that it means easing it after the fact, and chose it over writing about 20 cards themselves. From now on only the cards that
are written are judged: at most one in ten may have an invented main thing (second round: 3 of 87), and 3 and 4 stay as they are. What is not written is made up for by drawing more photos. By this line
the model as of `30a418d` may write the cards. Two things to keep in mind when reading a score: photos with foreign words in them are tested less, and no card of the owner's photos is checked for invented things, as no cloud
AI may see them.

What people wrote are descriptions made in front of the photo, not memories, so 3 compares with the nearest thing there is. For the made-up documents nobody wrote any: there only 1 and 2 count.

A photo does not leave the computer for this. Who may see the pictures is the owner's to say: a cloud AI may not, by the owner's decision in `CLAUDE.md`.

```bash
python -m scripts.library_trial test DRAW
```

opens a page of its own (port 8767), which shows one card after the other, a clue at a time, and keeps its notes in the folder of the draw. For people or programs that never saw the photos.

```bash
python -m scripts.library_trial score DRAW http://127.0.0.1:8766 http://127.0.0.1:8767
```

asks two running pages for the same cards, the version before first, and prints numbers only. It also plays the rounds with marks from `test` again on both. It can ask any version, also
an old one from another folder of the project, and leaves no notes there. Look at the odd cards; of the even ones only sums are printed. Do not change anything to suit them. `sheets DRAW
PAGE PAGE` makes unnamed sheets of the first photos for each subject; whoever counts the fitting ones writes `fine.json`, and `score` then prints the shares.

### Vague clues: three causes (2026-12-31)

A first self-test on the owner's library found them. Each was tried again on free pictures: the 3,554 photos, and among them 900 made-up screenshots and documents of 15 kinds (20%). 1,000 vague clues were
made from what people wrote: four short pieces, one of them wrong in a third. Half A was looked at, half B kept back. Shares are of clues whose photo is in the first 24.

| Cause | Before | Now |
|---|---|---|
| Words were added up one by one, and each counted as much as the sentence of all | four words 48% (A), 53% (B) | only the sentence: 71%, 74% |
| A screenshot fits any word a little better than a photo does | words for things to be seen: 44% screenshots and 39% right (A), 42% and 40% (B) | what all words have in common is taken off the clue: 17% and 53%, 13% and 57% |
| A word somewhere in a long text counted like a name on a sign | one ordinary word with letters: 52% screenshots | it counts by its part of the text: 26%. In a clue of several words by half at least, see below |
| A year that is remembered wrongly hid the photo | first word and year: 32%, and 54% of all photos gone (A) | "around 2015" takes one point a year off, four at most: 47%, none gone |

- With all of it four words bring 74% (A) and 77% (B). With one wrong word 38% became 64% (B). Chinese gains most: 41% to 73%, English 81% to 87%.
- Searches for documents and screenshots stay: the right kind makes up 70% to 72% of the first 24 in Chinese, 74% to 76% in English. Names on signs stay (73% to 74%), and so do places and "recent".
- What words have in common is one vector for English clues and one for all others (`any_word.npy`, 6 KB). 64 random words give the same as 1,600. Taking Chinese
  by itself would remove still more screenshots, but costs documents (69% to 59%), so it is not done.
- Several words weigh three times one word, against picks and names. 2 and 3 differ by a few points in the simulation, 1 is clearly worse.
- A date typed without "around" stays exact. Beside it stands "not sure of the date?", which makes it loose. The words are 大概, 大約, 可能, 好像, 左右, 前後, around, about and the like.
- A word remembered out of a long text comes less far in front now (in the first 24: 93% to 69%, 96% to 79%). For that a button shows only the pictures in which the words are written; in 9 of 10 cases these are 24 or fewer.
- How often people miss the year is made up here (half of them, by one or two), and the screenshots are drawn, so the levels say nothing about a real library.

**Pictures of text, looked at again.** On the owner's cards 12 wanted one, and with all words 6 of them came later than before and 4 earlier. 240 vague clues for the made-up documents showed why: their sort,
how they look, and words that stand in them. A word in the text had come to count next to nothing, and with four words the document was in the first 24 in 66% and 65%, before 78% and 71%.
With one word it was not worse. So in a clue of several words such a word counts by half at least. Checked on 480 clues that nothing was chosen on, in the first 24:

| | Documents, before | Documents, now | Photos, before | Photos, now |
|---|---|---|---|---|
| one word | 24% | 28% | 23% | 28% |
| two words | 55% | 54% | 38% | 56% |
| four words | 72% | 75% | 49% | 77% |

Screenshots are 23% to 26% of the first 24 for photos then, by chance it would be 21%.

#### Chinese words, helped by their English (2027-01-01)

On a fresh draw from the owner's library scenes were the weak part: with all words and no year 29% in the first 24, pictures of text 67%. The model reads English better than Chinese, so
every typed word that the dictionary knows now brings all its English meanings along. What was typed counts in full, for the meanings together half of that, and of several meanings the one that
fits a photo best counts for that photo, so none is taken for the right one. Once the user chooses a meaning of a word, only that one counts for it.

Each photo is looked for by clues from people's words (700) and by cards of the local model (184). Half A chose among ten ways, half B was looked at once. In the first 24, before and now:

| Words | People, A | People, B | Model, A | Model, B |
|---|---|---|---|---|
| one | 21%, 24% | 25%, 28% | 33%, 36% | 40%, 43% |
| two | 45%, 49% | 44%, 47% | 54%, 59% | 48%, 53% |
| three | 59%, 61% | 59%, 61% | 64%, 67% | 61%, 63% |
| four | 67%, 70% | 74%, 76% | 66%, 73% | 75%, 78% |

- With four words 39% to 54% of the photos come nearer and 15% to 28% go further away. So it is a small gain, but one in every row.
- **Once more on a draw that nothing was chosen on**, with the program itself (233 cards of the model, 231 clues from people's words; nearer / further away):

  | Words | Model | nearer / further | People | nearer / further |
  |---|---|---|---|---|
  | one | 23%, 22% | 106 / 57 | 19%, 20% | 93 / 47 |
  | two | 32%, 37% | 142 / 42 | 40%, 46% | 105 / 51 |
  | four | 58%, 60% | 100 / 61 | 70%, 73% | 94 / 38 |
- The kind of a document is found better: 36% of the first 24 are right before, 44% now (50 clues). For any noun 32% of the first 24 were screenshots before, 24% now. Cards for single documents, all
  draws together (198): four words 70 nearer and 35 further away, one word 49 and 68, and as many in the first 24 as before.
- **On the owner's library it did not pass** (`b6a74d0` against `938543c`, a third draw, 109 cards). Of the 55 kept back, all words bring 40% in place of 38% into the first 24, but all words with the years
  54% in place of 56%, and both had to rise. Over both halves more cards come nearer than go further away (all words 41 and 34, all words and years 40 and 28, two words 40 and 18), so the
  small gain may be real, but a draw of this size cannot show it. The owner's page stays on `938543c`. It stays in for the next version, see the larger model below.
- It costs time: one more sentence for the model for each meaning, in the middle 1 for one word and 7 for four, 13 in one of ten. That was 0.04 s each here. What was asked before is remembered.
- **Tried and left out:** leaving one word out in turn, so that a wrong one does less harm. It was worse in both sets (three words 59% to 56-57%).

#### What is still not found, and why (2027-01-01)

30 clues of four words, drawn by chance from those whose public photo is not in the first 24. Somebody who took no part looked at the photo and at the first 12 results, as small pictures: in 12 cases
at least half of the results fit the words as well as the photo does, so only more words can help. In 18 (14 to 21, some are close) worse ones came first. Mostly one of two things: a
word that was remembered wrongly took all the places (one "salad" in a clue about a ruin: 10 of 12 are food), or pages of text stood where photos should.

Both were tried on half A (601 clues of photos, 67 of documents; B was not looked at), and neither is built. Photos that come into the first 24 and those that fall out, all with four words:

| Tried | In | Out |
|---|---|---|
| every fourth place for what fits best without one of the words | 6 | 10 |
| each word once more by itself, with a limit to what one can add (best of 6 settings) | 3 | 3 |
| pages of text step back unless the clue fits them as a kind (best of 6 settings) | 6 | 4 |

So how the words are put together is used up. What is left is how well the model sees.

#### The larger model: not worth it (2027-01-01; the line was set before the download)

Same makers, same licence (Apache 2.0), same way of working. Downloaded to the cloud only, with the owner's yes, and asked with public pictures.

- Asked on half B, that nothing of this was chosen on: clues from people's words, cards of the local model, and the made-up documents. Same small pictures, same ranking, any-word vector made anew.
- **Worth it** if with four words the share of photos in the first 24 rises by 5 points or more in both sets, and documents do not fall by more than 2.
- Also measured: pictures a second, memory, and the time of one search. Every photo has to be read anew with it, so the owner decides with these numbers in hand.

Photos in the first 24 with four words, 4,454 pictures, whole pictures only:

| | Clues from people's words (372) | Cards of the local model (212) | Documents (35 and 42) | Pictures a second | Memory for them | One sentence |
|---|---|---|---|---|---|---|
| now: base, 224 px | 74.5% | 65.6% | 34%, 60% | 10.9 | 0.8 GB | 0.03 s |
| So400m, 224 px | 75.5% | 66.5% | 31%, 57% | 1.7 | 1.4 GB | 0.19 s |
| Large, 256 px | 73.1% | 68.9% | 29%, 57% | 2.6 | 1.3 GB | 0.13 s |

- **Neither reaches the line**, 5 points in both sets. With fewer words it is the same: between 2 points less and 5 more. So the model stays.
- They were used rightly: a whole description in Chinese brings its photo to the first place in 36% (base), 41% and 46% of 250 tries, in English in 52%, 51% and 50%. They understand Chinese a little better, but a vague clue
  does not say more to a model that sees more.
- The half that looks at pictures was the one with 4-bit numbers, as it is now. The full one (1.3 to 1.7 GB) was not tried.
- **The English meanings help all three**, also on this half that nothing was chosen on: without them, with four words, 153 photos are further away and 60 nearer for clues from people's words (base). They stay in.

The whole program (before the last two changes), old page against new, on two draws from these pictures (145 cards, dates made up): all words 45% to 59% before and 68% to 79% now; with the years 17% to 29% before and 75% to 83% now.

## What decides

| Number | Good enough | If not |
|---|---|---|
| Topics where the user found it | 8 of 10 | try the larger model |
| Steps to get there | middle 4 or fewer | more kinds of traces |
| Share of the first 24 photos that is picked, round by round (`judge`) | rises | the picks do not lead anywhere: look for another reason before anything else is built |
| Photos picked later, found with the help of the earlier picks (`judge`, also for topics of an earlier version) | clearly more in the first 24 than by the words alone | the same |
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

### Picking photos: what was wrong, and how a change is judged

The owner picked only right photos for two rounds, and the others did not get better; a word added after that did
nothing. Both were true, and the numbers of the version before had hidden it: they counted the picked photos themselves as found.

Now the test is `simulate.py`, on clues nobody chooses:

- **Judged on what the user never saw.** Half of the photos are kept away from the user. What counts is how many of the first
  20 of that half are right after each round.
- **Clues.** Words for what a person can see (83; a word counts only if the descriptions in 36 languages together predict where it is
  used), and sets of 40 to 250 photos that people described alike. The model that is tested has no part in this.
- **A user who errs.** Looks at 24 photos, overlooks right ones, picks 1 in 50 wrong ones, and picks the closest when none is right.
- **Two halves.** Numbers are set on one half of the clues. The other half is for the last look.

```bash
python -m scripts.library_trial.simulate FOLDER captions.jsonl --only picks
```

What was wrong, and what is done now:

| Fault | Now |
|---|---|
| Two photos were compared mostly by what all photos share, so a pick said little | What many photos share counts little, what is rare counts much |
| Every pick added more weight, so a later word drowned: it changed 8% of the page | All picks together weigh less than two sentences, however many they are. A word that is added makes one sentence with the topic |
| "Right" also meant "more than the others on the page", which pushed away right photos not pressed yet | A photo that is not picked means nothing |
| One press at a time, and the page moved after each | Many are picked, then one button |
| Photos nearly the same as a right one vanished, so the page always showed what was left over | Only the picked ones move to the row at the top |
| Picks were compared by the whole picture only | By the whole and its parts, half and half |

Right photos in the first 20 of those never shown, on clues that nothing was set on. The rule before got as many picks here, which its page did not allow:

| Clues | Picked of the right ones in sight | Rule | Start | 1 | 2 | 3 | 4 |
|---|---|---|---|---|---|---|---|
| Words (42) | 1 in 4 | before | 54% | 54% | 58% | 61% | 62% |
| | | now | 54% | 60% | 65% | 68% | 71% |
| Words (42) | 4 in 5 | before | 54% | 58% | 65% | 68% | 70% |
| | | now | 54% | 65% | 70% | 72% | 74% |
| Described alike (60) | 1 in 4 | before | 32% | 39% | 41% | 45% | 46% |
| | | now | 32% | 42% | 50% | 53% | 56% |
| Described alike (60) | 4 in 5 | before | 32% | 48% | 54% | 58% | 61% |
| | | now | 32% | 48% | 56% | 60% | 63% |
| A word is added after round 2, then only what fits both counts (100) | 1 in 4 | before | 53% | 51% | 24% | 28% | 28% |
| | | now | 53% | 59% | 35% | 38% | 41% |

As the page was used before, one right photo and then the next page, it is worse than that. This is what the owner saw:

| Clues, one right photo a round | Rule | Start | 1 | 2 | 3 | 4 |
|---|---|---|---|---|---|---|
| Words (42) | before | 54% | 43% | 43% | 45% | 46% |
| | now | 54% | 56% | 58% | 58% | 60% |
| Described alike (60) | before | 32% | 34% | 39% | 42% | 44% |
| | now | 32% | 36% | 40% | 42% | 45% |

- **Many picks at once do most of it**, more than the rule: after two rounds 70% against 58%. So picking must cost one click.
- **This is the end of what a better rule can do with these traces.** With every right photo of the user's half picked, 71% to 75% are reached. Nine other ways
  to learn from the picks (the photos in front as further examples, the nearest picks, a fitted border) were not better.
- Photos on the page that were not picked, taken as "not this", help a user who picks all and harm one who picks some. They are left out.
- The picks may count between 1 and 4 with nearly the same result. One pick alone must count little, or the next photos get worse at first.
- The last look was taken three times, after the rule, the parts and the weight of a single pick. Each was chosen on the other half.
- What this cannot show: series, screenshots, documents, brands and names of people. The photos are single
  ones from the web, and there are 3,554, not a whole library. Whether it holds on the real one, `judge` tells.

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
  - On the real library 1.2 to 1.3 originals a second are read. The drive was the first guess, and wrong: read in one go, eight at once, it
    stayed at 1.3. Opening takes under a second; finding the letters 5.5 s, because the first photos are full of text (113 letters more a
    photo). A line of text costs nearly a tenth of a second on one core, a photo without any 0.4 s in all.
  - Two causes were in the program. A group of 16 photos waited for its slowest, so only some 7 of 12 workers were busy. And eight lines
    were read together, which is slower than two. On 80 made-up originals, 30 of them full of text, on four cores: 1.9 a second before, 2.5
    now. The text differs in some 20 of 33,857 letters, mostly spaces, for better as often as for worse. Not yet measured on the real computer.
  - `read`, `letters` and `places` run below normal priority, so the computer stays usable meanwhile.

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

### Memory of the page

1.9 GB on the owner's computer, too much for a program to sell; now 1.31 GB there, 1.60 while starting. Measured in the cloud with a made-up library of the same size (31,069 photos):

| | Before | Now |
|---|---|---|
| In use after a search | 2,123 MB | 1,485 MB |
| The most while starting | 2,675 MB | 1,769 MB |

- The full text half begins with a table of 256,000 rows, 786 of its 1,129 MB, of which a sentence needs at most 64. It stays in the file, and
  the rows are read when needed (`table.py`). 80 sentences give the same vectors as before, to within 0.0000002.
- A sentence takes some 15 ms more, for the model no longer keeps a second, rearranged copy of its numbers (190 MB).
- Every photo was kept twice, once as "all its moments", which only a video needs. Of 80 rankings the first 24 photos are the same in every one;
  in the first 300, photos that fit equally well changed places by one or two.
- Most of what is left: the word pieces, the text half, and two vectors of 3 KB for each photo, so 100,000 photos add about 420 MB. That is for
  the app itself: the word pieces in a leaner form, and the photos in half the size.
