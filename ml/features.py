"""Shared audio feature extraction used by both training and live inference."""
import os
import numpy as np
import librosa

SR = 16000
CLIP_SECONDS = 5.0
N_MELS = 64
N_FFT = 1024
HOP = 256

ML_DIR = os.path.dirname(os.path.abspath(__file__))
YAMNET_DIR = os.path.join(ML_DIR, "pretrained", "yamnet")
ARTIFACT_DIR = os.path.join(ML_DIR, "artifacts")

# Road-acoustic event classes, grouped from ESC-50 categories.
CLASS_GROUPS = {
    "siren": ["siren"],
    "car_horn": ["car_horn"],
    "engine": ["engine"],
    "train": ["train"],
    "aircraft": ["airplane", "helicopter"],
    "glass_break": ["glass_breaking"],
    "alarm_bell": ["clock_alarm", "church_bells"],
    "cabin_human": ["crying_baby", "coughing", "sneezing", "laughing", "breathing", "snoring"],
    "ambient": ["rain", "wind", "thunderstorm", "sea_waves", "chirping_birds", "crickets"],
}
CLASSES = list(CLASS_GROUPS.keys())

# What the fleet platform does when a class is detected.
CLASS_POLICY = {
    "siren": {"label": "Emergency vehicle siren", "severity": "critical", "action": "duck_audio"},
    "car_horn": {"label": "Car horn", "severity": "warning", "action": "notify"},
    "engine": {"label": "Engine / traffic noise", "severity": "info", "action": "none"},
    "train": {"label": "Train / rail crossing", "severity": "warning", "action": "duck_audio"},
    "aircraft": {"label": "Aircraft overhead", "severity": "info", "action": "none"},
    "glass_break": {"label": "Glass breaking (possible break-in)", "severity": "critical", "action": "security_alert"},
    "alarm_bell": {"label": "Alarm / bell", "severity": "warning", "action": "notify"},
    "cabin_human": {"label": "Passenger sounds (cough, cry, laugh)", "severity": "info", "action": "none"},
    "ambient": {"label": "Ambient / weather", "severity": "info", "action": "none"},
}


def load_audio(path, sr=SR, seconds=CLIP_SECONDS):
    """Load mono audio, trim/pad to a fixed length and peak-normalise."""
    y, _ = librosa.load(path, sr=sr, mono=True, duration=None)
    target = int(sr * seconds)
    if len(y) > target:
        # keep the loudest window so short events inside long clips are not lost
        hop = sr // 2
        best, best_e = 0, -1.0
        for start in range(0, len(y) - target + 1, hop):
            e = float(np.sum(y[start:start + target] ** 2))
            if e > best_e:
                best, best_e = start, e
        y = y[best:best + target]
    elif len(y) < target:
        y = np.pad(y, (0, target - len(y)))
    peak = np.max(np.abs(y))
    if peak > 0:
        y = y / peak * 0.95
    return y.astype(np.float32)


def handcrafted_features(y, sr=SR):
    """~190-dim statistical descriptor (MFCC + deltas, spectral shape, chroma, energy)."""
    mfcc = librosa.feature.mfcc(y=y, sr=sr, n_mfcc=40, n_fft=N_FFT, hop_length=HOP)
    d1 = librosa.feature.delta(mfcc)
    stft = np.abs(librosa.stft(y, n_fft=N_FFT, hop_length=HOP))
    contrast = librosa.feature.spectral_contrast(S=stft, sr=sr)
    chroma = librosa.feature.chroma_stft(S=stft, sr=sr)
    centroid = librosa.feature.spectral_centroid(S=stft, sr=sr)
    bandwidth = librosa.feature.spectral_bandwidth(S=stft, sr=sr)
    rolloff = librosa.feature.spectral_rolloff(S=stft, sr=sr)
    flatness = librosa.feature.spectral_flatness(S=stft)
    zcr = librosa.feature.zero_crossing_rate(y, hop_length=HOP)
    rms = librosa.feature.rms(y=y, hop_length=HOP)
    parts = []
    for f in (mfcc, d1, contrast, chroma):
        parts += [f.mean(axis=1), f.std(axis=1)]
    for f in (centroid, bandwidth, rolloff, flatness, zcr, rms):
        parts += [f.mean(axis=1), f.std(axis=1), f.max(axis=1)]
    return np.concatenate(parts).astype(np.float32)


def log_mel(y, sr=SR):
    """Log-mel spectrogram, shape (N_MELS, frames), normalised per clip."""
    m = librosa.feature.melspectrogram(y=y, sr=sr, n_fft=N_FFT, hop_length=HOP, n_mels=N_MELS)
    lm = librosa.power_to_db(m, ref=np.max)
    return ((lm - lm.mean()) / (lm.std() + 1e-6)).astype(np.float32)


_yamnet = None
_yamnet_names = None


def yamnet():
    global _yamnet, _yamnet_names
    if _yamnet is None:
        import tensorflow as tf
        import csv
        _yamnet = tf.saved_model.load(YAMNET_DIR)
        with open(os.path.join(YAMNET_DIR, "assets", "yamnet_class_map.csv"), newline="") as fh:
            _yamnet_names = [row["display_name"] for row in csv.DictReader(fh)]
    return _yamnet, _yamnet_names


def yamnet_outputs(y):
    """Returns (pooled 2048-d embedding, mean AudioSet scores [521])."""
    model, _ = yamnet()
    scores, emb, _ = model(y)
    emb = emb.numpy()
    scores = scores.numpy()
    pooled = np.concatenate([emb.mean(axis=0), emb.max(axis=0)]).astype(np.float32)
    return pooled, scores.mean(axis=0)
