# Training our own plate finder and plate reader

The camera uses two models. The **finder** draws a box around each plate in the picture. The **reader** turns the
picture in the box into text. Both start as public models. The tools here train them further on photos from our
own cameras and say whether the result is better than what the cameras run today.

They run on a PC, not on the camera, and aren't part of a camera release.

## 1. Get the photos ready

Both are in the operator console, under **Check plates**.

- **Finder:** in *Mark plates*, draw a box around every plate in each whole photo, then *Download marked photos*.
  Photos need to come from at least two drives, because whole drives are kept aside for checking.
- **Reader:** in *Type the plate you see*, check or type the plates, then *Download labeled images*. If you can't read a
  plate for sure, use *Can't read it, delete*: a guessed label teaches the reader the wrong thing.

How many plates: about 300 for a first run of the reader, 500 for a clear answer. With 100, chance can easily hide a
real gain. Label slightly blurred plates too, if you can read them for sure. In a small trial with public plates made to
look out of focus, labeling those helped with blurred plates and didn't measurably change sharp ones.

The zips show real plates. Keep them on your own computer and delete them when you're done.

## 2. Set up the PC (once)

You need Python 3.10 to 3.13, about 10 GB of free disk, and git. An NVIDIA graphics card or an Apple M-series Mac
makes the training much faster, but a normal processor works too.

Windows (PowerShell):

```
git clone https://github.com/chrisabos/dalpr-device
cd dalpr-device
py -m venv .venv
.venv\Scripts\activate
pip install -r trainer/requirements.txt
python -m trainer.public trainer/work/base
```

With an NVIDIA card on Windows, run one more command before the `pip install` line: the one that
[pytorch.org](https://pytorch.org/get-started/locally/) shows when you pick Windows, Pip and the newest CUDA. Without it, PyTorch
won't use the card.

Mac or Linux:

```
git clone https://github.com/chrisabos/dalpr-device
cd dalpr-device
python3 -m venv .venv
source .venv/bin/activate
pip install -r trainer/requirements.txt
python -m trainer.public trainer/work/base
```

The last line downloads about 1.5 GB of public photos into the folder `trainer/work/base`. They are mixed in with ours, so
the models don't forget what they already know.

Later, start with `cd dalpr-device` and the `activate` line only.

## 3. Train

Put the zips in `dalpr-device/trainer/work`. Git and the release tool both skip that folder, so real plates in it can't be
published by mistake. Then:

```
python -m trainer.reader train trainer/work/plate-training-images.zip --base trainer/work/base --folds 5
python -m trainer.finder train trainer/work/marked-photos.zip --base trainer/work/base
```

Each prints how long is left, then a comparison with today's model, on plates the new one never saw. It ends with
one of these:

- **unlikely to be luck: it is better** (reader) or **It finds more plates** (finder): worth putting on a camera.
- **could be luck**: not enough labels to tell. Label more and run it again.
- **It is worse. Don't use it.**

`--folds 5` makes the reader train six times instead of once, so that every plate you typed counts in the score.
Leave it out once you have a couple of thousand.

The reader's comparison also shows clear, small, dark, washed out and blurred plates apart. After a change to the camera, such
as a corrected focus, look at the clear ones.

If a graphics card runs out of memory, add `--batch 16`. To see how today's models do without training, use `score` in
place of `train`.

## 4. Put it on a camera

The results are `reader.onnx` with `reader.yaml`, and `finder.onnx`, in the same folder. They run at the same speed as today's models. To
try them on one camera, copy them to it and name them in its `config.json`:

```
"ocr_model": "/var/lib/alpr-device/reader.onnx",
"detector_model": "/var/lib/alpr-device/finder.onnx"
```

To give them to every camera, put them in `device/data/`, set the defaults in `device/config.py` to `"reader.onnx"` and
`"finder.onnx"`, and make a signed release.

**A new finder changes the camera tuning score.** The score divides by the plates the finder found, so a round
that began with the old finder can't go on with the new one. Start a new round when it ships.

## How it works

- `finder_net.py` rebuilds the camera's finder in PyTorch, loads its weights, and writes the trained weights back into a copy
  of the same file. Nothing else about the file changes.
- `reader.py` does the same with the reader, through its author's own training files.
- Training pictures are cut the way the camera cuts its view, then darkened, blurred and made noisy at random.
- Plates marked "too small or blurred to read" are left out of both training and scores.
- Public data (`public.py`): OpenALPR benchmarks (AGPL-3.0) and Open Images (photos CC BY 2.0, boxes CC BY 4.0). Models
  trained with them, or with ours, are published with this repository.
