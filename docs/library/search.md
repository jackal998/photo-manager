# The search by words

State on 2027-01-02: being built, in small steps. In the code: the model and how it comes, and looking at the photos in the
background. Not yet: several moments of a video, the ranking, the search field. So nobody can switch it on from the screen. Browsing works without all of this.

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
- **It lies in** `search-model` in the folder of the app's own data. When it is deleted, it can be fetched again.
- **Memory:** the largest table of the text half stays on the disk (`infrastructure/onnx_table.py`). Measured with the
  trial: about 1 GB while somebody searches, which 1.1 GB on the disk would not suggest.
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

- **It opens no photo.** It looks at the small pictures that are there already. So it works with the NAS switched off, and no
  file can be kept from being deleted by it.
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
