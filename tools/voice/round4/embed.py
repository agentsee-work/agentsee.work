"""Speaker embeddings for round four (AGE-173): how alike two sounds are as VOICES, whatever the words.

  wespeaker(path)   WeSpeaker's ResNet34-LM (VoxCeleb), a 256-number speaker embedding, from its ONNX file
                    (Wespeaker/wespeaker-voxceleb-resnet34-LM, 26 MB, Apache-2.0 code, trained on VoxCeleb);
                    run on the processor. Independent of the model that makes the voice.

cos(a, b) is the cosine between two of them: 1 is the same direction. What a value MEANS is read off the
scale in compare.json (two halves of one take; different voices), never taken as a number on its own."""

import functools
import glob

import numpy as np
import soundfile as sf
from r4lib import HERE
from scipy.signal import resample_poly


@functools.cache
def _session():
    import onnxruntime as ort

    (p,) = glob.glob(
        str(
            HERE.parent
            / "models/hf/hub/models--Wespeaker--wespeaker-voxceleb-resnet34-LM/snapshots/*/voxceleb_resnet34_LM.onnx"
        )
    )
    return ort.InferenceSession(p, providers=["CPUExecutionProvider"])


def wespeaker(path_or_samples, sr=None):
    import torch
    import torchaudio.compliance.kaldi as kaldi

    if sr is None:
        x, sr = sf.read(path_or_samples, dtype="float32")
    else:
        x = path_or_samples
    if x.ndim > 1:
        x = x.mean(axis=1)
    if sr != 16000:
        x = resample_poly(x, 16000, sr).astype(np.float32)
    f = kaldi.fbank(
        torch.from_numpy(x)[None] * 32768,
        num_mel_bins=80,
        frame_length=25,
        frame_shift=10,
        dither=0.0,
        sample_frequency=16000,
        window_type="hamming",
        use_energy=False,
    )
    f = f - f.mean(dim=0, keepdim=True)
    e = _session().run(None, {"feats": f[None].numpy()})[0][0]
    return e / np.linalg.norm(e)


def cos(a, b):
    return round(float(a @ b / (np.linalg.norm(a) * np.linalg.norm(b))), 4)
