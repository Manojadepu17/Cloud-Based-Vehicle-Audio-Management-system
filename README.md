# SonicFleet: Cloud-Based Vehicle Audio Management

A real-time fleet audio platform. Operators program music, announcements and emergency
broadcasts for every vehicle. An on-board AI listens for road sounds (sirens, horns, trains,
glass breaking) and reacts on its own.

## Run

```bash
pip install -r requirements.txt
python app.py
```

Open http://127.0.0.1:5000 and sign in as `admin` / `admin123`. A demo fleet of six vehicles
starts driving along Hyderabad routes straight away.

To see the full loop, open a vehicle's **head unit** (Fleet → "Open head unit") in a second
tab. Click **Power on**, then from the Command Center play a track, change the volume or send
an emergency alert.

## Features

| Area | What it does |
|---|---|
| Landing page | Animated hero, live model accuracy, feature tour |
| Command Center | Live GPS map, KPIs, cabin-noise chart, live activity feed, per-vehicle play/stop/volume, fleet broadcast |
| Head unit (`/device/<key>`) | In-vehicle player. Authenticates with its own device key, plays audio, reports state, speaks emergency alerts, ducks audio when a siren is detected |
| Audio library | Multi-file drag-and-drop upload, YAMNet auto-categorisation and tags, preview, send to many vehicles |
| Scheduler | Daily / weekday / weekend / one-off windows across several vehicles. A background engine starts and stops playback on time |
| Emergency | Templates, severity levels, delivery and acknowledgement counts, "all clear" |
| AI Sound Lab | Model leaderboard, confusion matrix, per-class F1, training curves, live test with sample clips / microphone / upload, live road-event simulation |
| Analytics | Plays per day, detections, peak hours, per-vehicle activity, top tracks, alert acknowledgement rate |
| Admin | Roles (admin / operator / viewer), disable accounts, system-wide audit trail |

Real time is handled by Flask-SocketIO (WebSockets). Background workers push telemetry every
2 s, check schedules every 10 s, and can run the optional road-event simulation.

## Machine learning

Task: classify 5-second clips into 9 road-acoustic classes
(`siren, car_horn, engine, train, aircraft, glass_break, alarm_bell, cabin_human, ambient`).

- **Dataset:** [ESC-50](https://github.com/karolpiczak/ESC-50), 840 clips from 21 categories
  (also on [Kaggle](https://www.kaggle.com/datasets/mmoreaux/environmental-sound-classification-50)).
  It is downloaded to `ml/data/`.
- **Split:** official folds. 1–3 train (+2× augmentation: shift, gain, noise at 10–30 dB SNR),
  4 validation, 5 held-out test.
- **Models benchmarked:** Random Forest, SVM, XGBoost, LightGBM (190-d handcrafted DSP features),
  a CNN on log-mel spectrograms with SpecAugment, YAMNet (AudioSet) transfer learning with
  LogReg and deep-MLP heads, and a soft-voting ensemble.
- **Deployed model:** the best by macro F1 on the test fold. Results are in
  `ml/artifacts/metrics.json`.

Retrain (takes about 15 min on CPU; features are cached after the first run):

```bash
python -m ml.train
```

Tip: `ml/data/` (~650 MB) and `ml/artifacts/feature_cache.npz` are only needed for retraining.

## Notes

- Map tiles © OpenStreetMap contributors (needs internet). All JS/CSS libraries are vendored in `static/vendor/`.
- On Windows, LightGBM must be imported before scikit-learn/XGBoost (see the top of `app.py`) or it crashes.
- Existing databases are migrated automatically on start-up (new columns are added, data is kept).
