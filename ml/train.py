"""
Train and benchmark road-acoustic event classifiers on ESC-50.

    python -m ml.train            (from the project root)

Pipeline
  1. ESC-50 clips are grouped into 9 vehicle-relevant classes (see features.CLASS_GROUPS).
  2. Official ESC-50 folds are used so clips cut from the same recording never leak
     across splits:  folds 1-3 = train, fold 4 = validation, fold 5 = held-out test.
  3. Training clips are augmented (time shift, gain, background noise at random SNR).
  4. Model families:
       - classical ML on 190-d handcrafted descriptors: Random Forest, SVM, XGBoost, LightGBM
       - CNN trained from scratch on log-mel spectrograms with SpecAugment
       - transfer learning on YAMNet (AudioSet-pretrained) embeddings: LogReg + deep MLP head
       - soft-voting ensemble
  5. Everything is scored on the untouched test fold; the best model is deployed to the app.
"""
import os
import sys
import json
import time
import shutil
import warnings

import numpy as np
# LightGBM must load its OpenMP runtime before scikit-learn / xgboost do, otherwise it
# segfaults on Windows ("access violation reading 0x0").
import lightgbm  # noqa: F401
import pandas as pd
import joblib
from joblib import Parallel, delayed

warnings.filterwarnings("ignore")
os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "2")
os.environ.setdefault("LOKY_MAX_CPU_COUNT", str(os.cpu_count() or 4))

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ml import features as F  # noqa: E402

from sklearn.preprocessing import StandardScaler
from sklearn.pipeline import make_pipeline
from sklearn.ensemble import RandomForestClassifier
from sklearn.svm import SVC
from sklearn.linear_model import LogisticRegression
from sklearn.utils.class_weight import compute_class_weight, compute_sample_weight
from sklearn.metrics import accuracy_score, f1_score, classification_report, confusion_matrix
from lightgbm import LGBMClassifier
from xgboost import XGBClassifier

ESC_DIR = os.path.join(F.ML_DIR, "data", "ESC-50-master")
SAMPLES_DIR = os.path.join(F.ML_DIR, "samples")
OUT = F.ARTIFACT_DIR
SEED = 42
N_AUG = 2
rng = np.random.default_rng(SEED)


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


# --------------------------------------------------------------------------- data
def load_metadata():
    meta = pd.read_csv(os.path.join(ESC_DIR, "meta", "esc50.csv"))
    inverse = {esc: grp for grp, lst in F.CLASS_GROUPS.items() for esc in lst}
    missing = set(inverse) - set(meta["category"])
    assert not missing, f"unknown ESC-50 categories: {missing}"
    meta = meta[meta["category"].isin(inverse)].copy()
    meta["label"] = meta["category"].map(inverse)
    meta["y"] = meta["label"].map({c: i for i, c in enumerate(F.CLASSES)})
    meta["path"] = meta["filename"].map(lambda f: os.path.join(ESC_DIR, "audio", f))
    return meta.reset_index(drop=True)


def augment(y, seed):
    r = np.random.default_rng(seed)
    y = np.roll(y, r.integers(-len(y) // 3, len(y) // 3))
    y = y * r.uniform(0.6, 1.0)
    snr_db = r.uniform(10, 30)
    noise = r.normal(0, 1, len(y)).astype(np.float32)
    sig_p = np.mean(y ** 2) + 1e-9
    noise *= np.sqrt(sig_p / (10 ** (snr_db / 10)) / (np.mean(noise ** 2) + 1e-9))
    return np.clip(y + noise, -1, 1).astype(np.float32)


def _feat_pair(y):
    return F.handcrafted_features(y), F.log_mel(y)


def build_features(meta):
    log(f"Loading {len(meta)} clips ...")
    waves = Parallel(n_jobs=-1)(delayed(F.load_audio)(p) for p in meta["path"])

    items = []  # (wave, y, fold, is_aug)
    for w, lab, fold in zip(waves, meta["y"], meta["fold"]):
        items.append((w, lab, fold, False))
        if fold <= 3:  # augment training folds only
            for k in range(N_AUG):
                items.append((augment(w, int(rng.integers(1e9))), lab, fold, True))
    log(f"{len(items)} examples after augmentation; extracting handcrafted + log-mel ...")
    pairs = Parallel(n_jobs=-1, batch_size=16)(delayed(_feat_pair)(it[0]) for it in items)

    log("Extracting YAMNet embeddings ...")
    F.yamnet()
    emb = []
    for i, it in enumerate(items):
        emb.append(F.yamnet_outputs(it[0])[0])
        if (i + 1) % 500 == 0:
            log(f"  yamnet {i + 1}/{len(items)}")

    return {
        "hand": np.stack([p[0] for p in pairs]),
        "mel": np.stack([p[1] for p in pairs])[..., None],
        "yam": np.stack(emb),
        "y": np.array([it[1] for it in items]),
        "fold": np.array([it[2] for it in items]),
        "aug": np.array([it[3] for it in items]),
    }


# --------------------------------------------------------------------------- models
def train_sklearn(name, model, Xtr, ytr, sample_weight=None):
    t = time.time()
    if sample_weight is not None:
        step = model.steps[-1][0] if hasattr(model, "steps") else None
        kw = {f"{step}__sample_weight": sample_weight} if step else {"sample_weight": sample_weight}
        model.fit(Xtr, ytr, **kw)
    else:
        model.fit(Xtr, ytr)
    return model, time.time() - t


def spec_augment(x, y):
    import tensorflow as tf
    n_mels, n_frames = F.N_MELS, x.shape[1]
    f = tf.random.uniform([], 0, 12, dtype=tf.int32)
    f0 = tf.random.uniform([], 0, n_mels - f, dtype=tf.int32)
    fmask = tf.concat([tf.ones([f0, 1, 1]), tf.zeros([f, 1, 1]), tf.ones([n_mels - f0 - f, 1, 1])], 0)
    t = tf.random.uniform([], 0, 40, dtype=tf.int32)
    t0 = tf.random.uniform([], 0, n_frames - t, dtype=tf.int32)
    tmask = tf.concat([tf.ones([1, t0, 1]), tf.zeros([1, t, 1]), tf.ones([1, n_frames - t0 - t, 1])], 1)
    return x * fmask * tmask, y


def build_cnn(input_shape, n_classes):
    from tensorflow import keras
    from tensorflow.keras import layers

    def block(x, filters, drop):
        x = layers.Conv2D(filters, 3, padding="same", use_bias=False)(x)
        x = layers.BatchNormalization()(x)
        x = layers.Activation("relu")(x)
        x = layers.Conv2D(filters, 3, padding="same", use_bias=False)(x)
        x = layers.BatchNormalization()(x)
        x = layers.Activation("relu")(x)
        x = layers.MaxPooling2D(2)(x)
        return layers.Dropout(drop)(x)

    inp = keras.Input(shape=input_shape)
    x = block(inp, 24, 0.1)
    x = block(x, 48, 0.2)
    x = block(x, 96, 0.3)
    x = block(x, 160, 0.3)
    x = layers.GlobalAveragePooling2D()(x)
    x = layers.Dense(128, activation="relu")(x)
    x = layers.Dropout(0.4)(x)
    out = layers.Dense(n_classes, activation="softmax")(x)
    model = keras.Model(inp, out, name="logmel_cnn")
    model.compile(optimizer=keras.optimizers.Adam(1e-3), loss="sparse_categorical_crossentropy", metrics=["accuracy"])
    return model


def build_yamnet_head(dim, n_classes):
    from tensorflow import keras
    from tensorflow.keras import layers
    inp = keras.Input(shape=(dim,))
    x = layers.Dropout(0.2)(inp)
    x = layers.Dense(512, activation="relu", kernel_regularizer=keras.regularizers.l2(1e-4))(x)
    x = layers.BatchNormalization()(x)
    x = layers.Dropout(0.5)(x)
    x = layers.Dense(128, activation="relu")(x)
    x = layers.Dropout(0.3)(x)
    out = layers.Dense(n_classes, activation="softmax")(x)
    model = keras.Model(inp, out, name="yamnet_head")
    model.compile(optimizer=keras.optimizers.Adam(5e-4), loss="sparse_categorical_crossentropy", metrics=["accuracy"])
    return model


def fit_keras(model, Xtr, ytr, Xva, yva, class_weight, epochs, batch, specaug=False):
    import tensorflow as tf
    from tensorflow import keras
    ds = tf.data.Dataset.from_tensor_slices((Xtr, ytr)).shuffle(len(Xtr), seed=SEED)
    if specaug:
        ds = ds.map(spec_augment, num_parallel_calls=tf.data.AUTOTUNE)
    ds = ds.batch(batch).prefetch(tf.data.AUTOTUNE)
    cbs = [
        keras.callbacks.EarlyStopping(monitor="val_accuracy", patience=14, restore_best_weights=True),
        keras.callbacks.ReduceLROnPlateau(monitor="val_loss", factor=0.5, patience=5, min_lr=1e-5),
    ]
    t = time.time()
    hist = model.fit(ds, validation_data=(Xva, yva), epochs=epochs, class_weight=class_weight,
                     callbacks=cbs, verbose=2)
    return model, time.time() - t, {k: [float(v) for v in vals] for k, vals in hist.history.items()}


# --------------------------------------------------------------------------- evaluation
def evaluate(name, family, proba, yte, train_s, infer_ms, extra=None):
    pred = proba.argmax(1)
    rep = classification_report(yte, pred, target_names=F.CLASSES, output_dict=True, zero_division=0)
    res = {
        "name": name,
        "family": family,
        "accuracy": float(accuracy_score(yte, pred)),
        "macro_f1": float(f1_score(yte, pred, average="macro")),
        "weighted_f1": float(f1_score(yte, pred, average="weighted")),
        "train_seconds": round(train_s, 1),
        "infer_ms_per_clip": round(infer_ms, 2),
        "per_class": {c: {k: float(rep[c][k]) for k in ("precision", "recall", "f1-score", "support")} for c in F.CLASSES},
        "confusion_matrix": confusion_matrix(yte, pred, labels=range(len(F.CLASSES))).tolist(),
    }
    if extra:
        res.update(extra)
    log(f"  {name:<22} acc={res['accuracy']:.3f}  macroF1={res['macro_f1']:.3f}  train={train_s:.0f}s")
    return res


def timed_proba(fn, X):
    t = time.time()
    p = fn(X)
    return p, (time.time() - t) * 1000 / len(X)


def save_plots(results, best):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import seaborn as sns

    plt.style.use("dark_background")
    cm = np.array(best["confusion_matrix"])
    cmn = cm / cm.sum(axis=1, keepdims=True)
    fig, ax = plt.subplots(figsize=(8, 6.5), facecolor="#0b1220")
    sns.heatmap(cmn, annot=cm, fmt="d", cmap="mako", xticklabels=F.CLASSES, yticklabels=F.CLASSES,
                cbar_kws={"label": "recall"}, ax=ax)
    ax.set_facecolor("#0b1220")
    ax.set_xlabel("Predicted")
    ax.set_ylabel("True")
    ax.set_title(f"Confusion matrix - {best['name']} (held-out fold 5)")
    plt.tight_layout()
    fig.savefig(os.path.join(OUT, "confusion_matrix.png"), dpi=130, facecolor=fig.get_facecolor())
    plt.close(fig)


def copy_demo_samples(meta):
    os.makedirs(SAMPLES_DIR, exist_ok=True)
    test = meta[meta["fold"] == 5]
    for label, grp in test.groupby("label"):
        for i, (_, row) in enumerate(grp.sample(n=min(2, len(grp)), random_state=SEED).iterrows()):
            shutil.copy(row["path"], os.path.join(SAMPLES_DIR, f"{label}_{i + 1}.wav"))


# --------------------------------------------------------------------------- main
CACHE = os.path.join(OUT, "feature_cache.npz")


def extract_only():
    """Runs in a child process: TensorFlow (YAMNet) and LightGBM's OpenMP runtime
    crash when loaded into the same Windows process, so features are built separately."""
    os.makedirs(OUT, exist_ok=True)
    meta = load_metadata()
    D = build_features(meta)
    np.savez_compressed(CACHE, **D)


def main():
    import subprocess
    os.makedirs(OUT, exist_ok=True)
    np.random.seed(SEED)

    meta = load_metadata()
    log("Class distribution: " + ", ".join(f"{c}={n}" for c, n in meta["label"].value_counts().items()))
    copy_demo_samples(meta)

    if not os.path.exists(CACHE):
        subprocess.run([sys.executable, "-u", "-m", "ml.train", "--extract-only"], check=True,
                       cwd=os.path.dirname(F.ML_DIR))
    log("Loading cached features")
    D = dict(np.load(CACHE))

    y, fold, aug = D["y"], D["fold"], D["aug"]
    tr, trv = fold <= 3, fold <= 4           # trv = train+val (for models without early stopping)
    va, te = (fold == 4), (fold == 5)
    yte = y[te]
    n_cls = len(F.CLASSES)
    cw = compute_class_weight("balanced", classes=np.arange(n_cls), y=y[trv])
    cw_dict = dict(enumerate(cw))
    log(f"train={tr.sum()} (incl. aug)  val={va.sum()}  test={te.sum()}")

    results, probas, models = [], {}, {}

    # ---- classical ML on handcrafted features
    log("Training classical models on handcrafted features ...")
    Xh = D["hand"]
    classical = {
        "Random Forest": make_pipeline(StandardScaler(), RandomForestClassifier(
            n_estimators=600, class_weight="balanced_subsample", n_jobs=-1, random_state=SEED)),
        "SVM (RBF)": make_pipeline(StandardScaler(), SVC(
            C=10, gamma="scale", probability=True, class_weight="balanced", random_state=SEED)),
        "XGBoost": make_pipeline(StandardScaler(), XGBClassifier(
            n_estimators=500, max_depth=6, learning_rate=0.05, subsample=0.8, colsample_bytree=0.6,
            tree_method="hist", n_jobs=-1, random_state=SEED, eval_metric="mlogloss")),
        "LightGBM": make_pipeline(StandardScaler(), LGBMClassifier(
            n_estimators=600, learning_rate=0.04, num_leaves=31, subsample=0.8, subsample_freq=1,
            colsample_bytree=0.6, class_weight="balanced", random_state=SEED, verbose=-1)),
    }
    for name, mdl in classical.items():
        sw = compute_sample_weight("balanced", y[trv]) if name == "XGBoost" else None
        mdl, secs = train_sklearn(name, mdl, Xh[trv], y[trv], sw)
        p, ms = timed_proba(mdl.predict_proba, Xh[te])
        results.append(evaluate(name, "Classical ML - handcrafted features", p, yte, secs, ms))
        probas[name], models[name] = p, mdl

    # ---- CNN on log-mel  (TensorFlow is imported only after the LightGBM/XGBoost models are done)
    import tensorflow as tf
    tf.random.set_seed(SEED)
    log("Training log-mel CNN (SpecAugment) ...")
    Xm = D["mel"]
    cnn = build_cnn(Xm.shape[1:], n_cls)
    cnn, secs, hist_cnn = fit_keras(cnn, Xm[tr], y[tr], Xm[va], y[va], cw_dict, epochs=60, batch=32, specaug=True)
    p, ms = timed_proba(lambda X: cnn.predict(X, verbose=0), Xm[te])
    results.append(evaluate("CNN (log-mel)", "Deep learning - trained from scratch", p, yte, secs, ms,
                            {"params": int(cnn.count_params()), "epochs": len(hist_cnn["loss"])}))
    probas["CNN (log-mel)"] = p
    cnn.save(os.path.join(OUT, "cnn_logmel.keras"))

    # ---- YAMNet transfer learning
    log("Training YAMNet transfer-learning heads ...")
    Xy = D["yam"]
    lr = make_pipeline(StandardScaler(), LogisticRegression(C=0.5, max_iter=4000, class_weight="balanced"))
    lr, secs = train_sklearn("YAMNet + LogReg", lr, Xy[trv], y[trv])
    p, ms = timed_proba(lr.predict_proba, Xy[te])
    results.append(evaluate("YAMNet + LogReg", "Transfer learning - AudioSet YAMNet", p, yte, secs, ms))
    probas["YAMNet + LogReg"], models["YAMNet + LogReg"] = p, lr

    scaler = StandardScaler().fit(Xy[tr])
    head = build_yamnet_head(Xy.shape[1], n_cls)
    head, secs, hist_head = fit_keras(head, scaler.transform(Xy[tr]), y[tr], scaler.transform(Xy[va]), y[va],
                                      cw_dict, epochs=150, batch=64)
    p, ms = timed_proba(lambda X: head.predict(scaler.transform(X), verbose=0), Xy[te])
    results.append(evaluate("YAMNet + Deep MLP", "Transfer learning - AudioSet YAMNet", p, yte, secs, ms,
                            {"params": int(head.count_params()), "epochs": len(hist_head["loss"])}))
    probas["YAMNet + Deep MLP"] = p
    head.save(os.path.join(OUT, "yamnet_head.keras"))
    joblib.dump(scaler, os.path.join(OUT, "yamnet_head_scaler.joblib"))

    # ---- Soft-voting ensemble (members fixed up-front: two YAMNet heads + best-in-class classical)
    members = ["YAMNet + Deep MLP", "YAMNet + LogReg", "SVM (RBF)"]
    p = np.mean([probas[m] for m in members], axis=0)
    ens_ms = sum(r["infer_ms_per_clip"] for r in results if r["name"] in members)
    results.append(evaluate("Ensemble (soft vote)", "Ensemble - YAMNet MLP + YAMNet LogReg + SVM", p, yte,
                            sum(r["train_seconds"] for r in results if r["name"] in members), ens_ms,
                            {"members": members}))

    for name, mdl in models.items():
        joblib.dump(mdl, os.path.join(OUT, f"{name.lower().replace(' ', '_').replace('(', '').replace(')', '').replace('+', 'plus')}.joblib"))

    results.sort(key=lambda r: (r["macro_f1"], r["accuracy"]), reverse=True)
    best = results[0]
    save_plots(results, best)

    counts = meta["label"].value_counts().to_dict()
    report = {
        "trained_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "dataset": {
            "name": "ESC-50 (Environmental Sound Classification)",
            "source": "https://github.com/karolpiczak/ESC-50",
            "kaggle": "https://www.kaggle.com/datasets/mmoreaux/environmental-sound-classification-50",
            "clips_used": int(len(meta)),
            "clip_seconds": 5,
            "class_counts": {c: int(counts[c]) for c in F.CLASSES},
            "class_groups": F.CLASS_GROUPS,
            "split": "ESC-50 folds 1-3 train (+2x augmentation), fold 4 validation, fold 5 held-out test",
            "test_clips": int(te.sum()),
        },
        "classes": F.CLASSES,
        "policy": F.CLASS_POLICY,
        "best_model": best["name"],
        "leaderboard": results,
        "history": {"cnn": hist_cnn, "yamnet_head": hist_head},
    }
    with open(os.path.join(OUT, "metrics.json"), "w") as fh:
        json.dump(report, fh, indent=2)
    with open(os.path.join(OUT, "deploy.json"), "w") as fh:
        json.dump({"model": best["name"], "members": best.get("members", [best["name"]]), "classes": F.CLASSES}, fh, indent=2)

    log("=" * 60)
    for r in results:
        log(f"{r['name']:<22} acc={r['accuracy']:.3f} macroF1={r['macro_f1']:.3f}")
    log(f"Deployed model: {best['name']}")


if __name__ == "__main__":
    if "--extract-only" in sys.argv:
        extract_only()
    else:
        main()
