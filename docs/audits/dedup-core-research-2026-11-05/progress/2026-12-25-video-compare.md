# Comparing videos by content (research, nothing built)

- Today two videos group only when their bytes are equal, or as one Live Photo. A copy that
  was converted or made smaller stays alone.
- **What works on made-up videos:** `../video-probe.py` takes two pictures 0.4 s apart at
  five places, and compares what looks the same and what moved between the two. Same
  recording = length within 0.25 s, least alike place at least 0.8, median movement at
  least 0.5.
- Measured on 60 generated recordings (30 scenes, each filmed twice; hand-held, tripod,
  pan, dark, dim, one small mover) with nine altered copies of 30 of them, plus 8 turned
  ones and 6 scenes where nothing moves:

  | Pairs | Called the same |
  |---|---|
  | Copies: other container, H.264, smaller, 15 fps, other tone, no sound, turned | 848 of 848 |
  | The same scene filmed again | 0 of 300 |
  | Another scene | 0 of 58,631 |
  | Copies with the start or the sides cut off | 0 of 510 |
  | Nothing moves: a copy / filmed again | 0 of 6 / 0 of 12 |

  Movement of true copies is at least 0.62, of anything else at most 0.27.
- **What does not work:** looks alone. 25 of the 300 second takes have the same length and
  look alike (up to 0.99, tripod). Frame sizes from the index: copies and second takes
  overlap. The sound track is equal only when the converter copied it.
- The rotation note must be applied: without it a turned copy scores about 0.
- **Cost for one video, one core at 2.3 GHz:** full HD H.264 0.4 s, full HD HEVC 1.4 s, a
  noisy 4K 60 fps 10-bit HEVC 12 s; 5 to 33 MB read again. Skipping the pictures no other
  picture needs takes about 40% off HEVC, and lost 6 of the 848 pairs (one dark 15 fps
  copy, look 0.79). Only videos that have another one of the same length need it.
- **Decoder:** the app has none that is enough. pillow-heif brings HEVC only, many copies
  are H.264. PyAV 18.1.1 reads both; its Windows wheel is 29 MB. It would be a new runtime
  dependency, so the owner decides.
- **Not checked on real videos.** Real noise, HDR to SDR, variable frame rate and slow
  motion are open; the limits above come from made-up videos and must hold there unchanged.
- If it is built: group as similar only and never mark, because a copy with less picture or
  no sound is not the same file. It changes the grouping version, and the facts of videos
  have to be read again once.
