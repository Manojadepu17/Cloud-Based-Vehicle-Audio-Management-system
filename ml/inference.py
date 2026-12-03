"""Live inference engine used by the Flask app.

Loads whichever model train.py deployed (deploy.json) plus YAMNet, and exposes
  - classify_event(path): road-acoustic event detection (trained model)
  - auto_tag(path): library auto-categorisation from YAMNet's AudioSet head
"""
import os
import json
import time
import threading

import numpy as np

from ml import features as F

_TAG_GROUPS = {
    "music": ["Music", "Musical instrument", "Pop music", "Rock music", "Hip hop music", "Electronic music",
              "Singing", "Guitar", "Piano", "Drum", "Song", "Classical music", "Music of Bollywood"],
    "announcement": ["Speech", "Narration, monologue", "Conversation", "Speech synthesizer",
                     "Male speech, man speaking", "Female speech, woman speaking", "Public address"],
    "emergency": ["Siren", "Civil defense siren", "Police car (siren)", "Ambulance (siren)",
                  "Fire engine, fire truck (siren)", "Emergency vehicle", "Alarm", "Buzzer", "Smoke detector, smoke alarm"],
}


def _slug(name):
    return name.lower().replace(" ", "_").replace("(", "").replace(")", "").replace("+", "plus")


class AcousticEngine:
    def __init__(self):
        self._lock = threading.Lock()
        self.ready = False
        self.error = None
        self.deploy = None
        self.metrics = None

    # ------------------------------------------------------------------ loading
    def available(self):
        return os.path.exists(os.path.join(F.ARTIFACT_DIR, "deploy.json"))

    def load(self):
        with self._lock:
            if self.ready:
                return True
            try:
                os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "2")
                import joblib
                F.yamnet()
                self._joblib = joblib
                if self.available():
                    with open(os.path.join(F.ARTIFACT_DIR, "deploy.json")) as fh:
                        self.deploy = json.load(fh)
                    self._members = {m: self._load_member(m) for m in self.deploy["members"]}
                self.ready = True
            except Exception as exc:  # keep the web app alive even if ML is missing
                self.error = str(exc)
            return self.ready

    def _load_member(self, name):
        from tensorflow import keras
        if name == "YAMNet + Deep MLP":
            head = keras.models.load_model(os.path.join(F.ARTIFACT_DIR, "yamnet_head.keras"))
            scaler = self._joblib.load(os.path.join(F.ARTIFACT_DIR, "yamnet_head_scaler.joblib"))
            return ("yam", lambda X: head.predict(scaler.transform(X), verbose=0))
        if name == "CNN (log-mel)":
            cnn = keras.models.load_model(os.path.join(F.ARTIFACT_DIR, "cnn_logmel.keras"))
            return ("mel", lambda X: cnn.predict(X, verbose=0))
        mdl = self._joblib.load(os.path.join(F.ARTIFACT_DIR, f"{_slug(name)}.joblib"))
        kind = "yam" if name.startswith("YAMNet") else "hand"
        return (kind, mdl.predict_proba)

    def load_async(self):
        threading.Thread(target=self.load, daemon=True).start()

    # ------------------------------------------------------------------ inference
    def _yamnet_tags(self, scores, top=5):
        _, names = F.yamnet()
        idx = np.argsort(scores)[::-1][:top]
        return [{"name": names[i], "score": round(float(scores[i]), 3)} for i in idx]

    def classify_event(self, path):
        if not self.load() or not self.deploy:
            raise RuntimeError(self.error or "No trained model found - run `python -m ml.train` first.")
        t0 = time.time()
        y = F.load_audio(path)
        emb, scores = F.yamnet_outputs(y)
        feats = {"yam": emb[None, :]}
        probs = []
        for kind, fn in self._members.values():
            if kind not in feats:
                feats[kind] = F.handcrafted_features(y)[None, :] if kind == "hand" else F.log_mel(y)[None, ..., None]
            probs.append(fn(feats[kind])[0])
        p = np.mean(probs, axis=0)
        order = np.argsort(p)[::-1]
        label = F.CLASSES[order[0]]
        return {
            "label": label,
            "confidence": round(float(p[order[0]]), 4),
            "probabilities": {F.CLASSES[i]: round(float(p[i]), 4) for i in order},
            "policy": F.CLASS_POLICY[label],
            "audioset_tags": self._yamnet_tags(scores),
            "model": self.deploy["model"],
            "latency_ms": round((time.time() - t0) * 1000, 1),
        }

    def auto_tag(self, path):
        """Suggest a library category + tags + duration for an uploaded track."""
        if not self.load():
            return None
        import librosa
        duration = float(librosa.get_duration(path=path))
        # sample up to 3 windows across the track so long songs are judged fairly
        _, names = F.yamnet()
        sr = F.SR
        offsets = [0.0] if duration <= 12 else [duration * 0.1, duration * 0.45, duration * 0.8]
        agg = None
        for off in offsets:
            y, _ = librosa.load(path, sr=sr, mono=True, offset=off, duration=10.0)
            if len(y) < sr // 2:
                continue
            _, s = F.yamnet_outputs(y.astype(np.float32))
            agg = s if agg is None else agg + s
        if agg is None:
            return {"category": "general", "confidence": 0.0, "tags": [], "duration": duration}
        agg = agg / len(offsets)
        name_idx = {n: i for i, n in enumerate(names)}
        group_scores = {g: float(max(agg[name_idx[n]] for n in lst if n in name_idx)) for g, lst in _TAG_GROUPS.items()}
        cat, conf = max(group_scores.items(), key=lambda kv: kv[1])
        if conf < 0.15:
            cat = "general"
        return {"category": cat, "confidence": round(conf, 3), "group_scores": group_scores,
                "tags": self._yamnet_tags(agg), "duration": duration}


engine = AcousticEngine()


def load_metrics():
    p = os.path.join(F.ARTIFACT_DIR, "metrics.json")
    if not os.path.exists(p):
        return None
    with open(p) as fh:
        return json.load(fh)
