"""Makes any_word.npy: what the vectors of all words have in common, for English and for words of all languages.

    python -m scripts.library_trial.build_any_word FOLDER

FOLDER is a trial folder with the model. The words are drawn at random from meanings.xz, half of them Chinese and half their
English. 64 words give nearly the same as 1,600.
"""
from __future__ import annotations

from pathlib import Path
import random
import sys

import numpy as np

from scripts.library_trial.meanings import Meanings
from scripts.library_trial.model import ANY_WORD, Model

_EACH = 400


def main() -> None:
    dictionary, model = Meanings(), Model(Path(sys.argv[1]) / "model")
    words = random.Random(1).sample(sorted(word for word in dictionary.words() if 2 <= len(word) <= 4), _EACH)
    chinese = np.mean([model.plain(word) for word in words], axis=0)
    english = np.mean([model.plain(dictionary.of(word)[0].english) for word in words], axis=0)
    np.save(ANY_WORD, np.stack([english, (english + chinese) / 2]).astype(np.float32))


if __name__ == "__main__":
    main()
