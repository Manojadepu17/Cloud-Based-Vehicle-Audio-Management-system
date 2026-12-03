"""Real-time engine: WebSocket handlers + background workers.

  * TelemetryWorker  - simulates the in-vehicle gateway: GPS along real Hyderabad corridors,
                       speed, cabin noise level, LTE signal. Pushed to dashboards every 2 s.
  * ScheduleWorker   - fires audio schedules on time and stops them when their window closes.
  * DemoEventWorker  - (optional "autopilot") replays held-out ESC-50 clips from random vehicles
                       through the live ML pipeline, as if cabin microphones were streaming.
"""
import math
import os
import random
import threading
import time
from datetime import datetime, timezone

from flask import request
from flask_login import current_user
from flask_socketio import join_room

from extensions import socketio
from models import db, Vehicle, Schedule, AudioFile, EmergencyAlert
import services as S

# Loops of (lat, lng, place) along real Hyderabad corridors.
ROUTES = [
    {"name": "HITEC City - Gachibowli loop", "points": [
        (17.4486, 78.3908, "HITEC City"), (17.4435, 78.3772, "Mindspace"), (17.4401, 78.3489, "Gachibowli"),
        (17.4239, 78.3483, "Financial District"), (17.4213, 78.3667, "Nanakramguda"), (17.4326, 78.3847, "Kondapur")]},
    {"name": "Banjara Hills - Jubilee Hills", "points": [
        (17.4156, 78.4347, "Banjara Hills Rd 1"), (17.4239, 78.4210, "Road No. 12"), (17.4326, 78.4071, "Jubilee Hills Checkpost"),
        (17.4300, 78.3900, "Film Nagar"), (17.4180, 78.4000, "Road No. 36"), (17.4090, 78.4220, "Masab Tank")]},
    {"name": "Secunderabad - Begumpet", "points": [
        (17.4399, 78.4983, "Secunderabad Stn"), (17.4435, 78.4780, "Paradise Circle"), (17.4440, 78.4630, "Begumpet"),
        (17.4370, 78.4480, "Ameerpet"), (17.4250, 78.4600, "Khairatabad"), (17.4300, 78.4900, "Tank Bund")]},
    {"name": "Charminar - Old City", "points": [
        (17.3616, 78.4747, "Charminar"), (17.3700, 78.4800, "Afzal Gunj"), (17.3780, 78.4700, "Koti"),
        (17.3720, 78.4560, "Nampally"), (17.3600, 78.4550, "Mehdipatnam Rd"), (17.3530, 78.4650, "Falaknuma")]},
    {"name": "LB Nagar - Dilsukhnagar", "points": [
        (17.3457, 78.5522, "LB Nagar"), (17.3688, 78.5247, "Dilsukhnagar"), (17.3850, 78.5100, "Malakpet"),
        (17.3950, 78.5250, "Amberpet"), (17.3750, 78.5450, "Kothapet"), (17.3550, 78.5600, "Vanasthalipuram")]},
    {"name": "Airport Expressway", "points": [
        (17.2403, 78.4294, "RGI Airport"), (17.2700, 78.4300, "Shamshabad"), (17.3000, 78.4250, "Aramghar"),
        (17.3300, 78.4350, "PVNR Expressway"), (17.3100, 78.4500, "Mailardevpally"), (17.2750, 78.4450, "Gaganpahad")]},
]

MAX_SPEED = {"car": 70, "bus": 50, "truck": 55, "bike": 60}

_started = False
_state = {}            # vehicle_id -> telemetry dict
_state_lock = threading.Lock()
DEMO = {"enabled": False, "user_id": None}


def telemetry_for(vehicle_id):
    with _state_lock:
        return dict(_state.get(vehicle_id, {}))


def _haversine_km(a, b):
    lat1, lon1, lat2, lon2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(h))


def _bearing(a, b):
    lat1, lat2 = math.radians(a[0]), math.radians(b[0])
    dl = math.radians(b[1] - a[1])
    x = math.sin(dl) * math.cos(lat2)
    y = math.cos(lat1) * math.sin(lat2) - math.sin(lat1) * math.cos(lat2) * math.cos(dl)
    return (math.degrees(math.atan2(x, y)) + 360) % 360


def _init_state(v):
    route = ROUTES[(v.route_id or v.id) % len(ROUTES)]
    seg = v.id % len(route["points"])
    p = route["points"][seg]
    return {
        "route": route, "seg": seg, "frac": random.random() * 0.8,
        "lat": v.latitude or p[0], "lng": v.longitude or p[1], "speed": random.uniform(15, 40),
        "heading": 0.0, "cabin_db": 55.0, "signal": random.randint(70, 98), "odometer": random.uniform(12000, 90000),
        "stop_ticks": 0, "place": p[2], "ducked_until": 0.0,
    }


def _step(v, st, dt):
    pts = st["route"]["points"]
    moving = v.status == "online"
    if moving:
        if st["stop_ticks"] > 0:                       # waiting at a signal
            st["stop_ticks"] -= 1
            st["speed"] = max(0.0, st["speed"] - 15)
        else:
            st["speed"] = min(MAX_SPEED.get(v.vehicle_type, 60), max(8.0, st["speed"] + random.uniform(-7, 7)))
            if random.random() < 0.04:
                st["stop_ticks"] = random.randint(3, 8)
        dist = st["speed"] * dt / 3600.0
        while dist > 0:
            a, b = pts[st["seg"]], pts[(st["seg"] + 1) % len(pts)]
            seg_len = max(_haversine_km(a, b), 1e-6)
            remaining = seg_len * (1 - st["frac"])
            if dist < remaining:
                st["frac"] += dist / seg_len
                dist = 0
            else:
                dist -= remaining
                st["seg"] = (st["seg"] + 1) % len(pts)
                st["frac"] = 0.0
        a, b = pts[st["seg"]], pts[(st["seg"] + 1) % len(pts)]
        st["lat"] = a[0] + (b[0] - a[0]) * st["frac"]
        st["lng"] = a[1] + (b[1] - a[1]) * st["frac"]
        st["heading"] = _bearing(a, b)
        st["place"] = (a if st["frac"] < 0.5 else b)[2]
        st["odometer"] += st["speed"] * dt / 3600.0
    else:
        st["speed"] = 0.0
    playing = v.now_playing not in (None, "", "Nothing")
    base = 42 if not moving else 50 + st["speed"] * 0.32
    st["cabin_db"] = round(base + (v.volume * 0.12 if playing else 0) + random.gauss(0, 1.5), 1)
    st["signal"] = int(min(100, max(20, st["signal"] + random.randint(-4, 4)))) if v.status != "offline" else 0


def _telemetry_loop(app):
    tick = 0
    interval = app.config["TELEMETRY_INTERVAL"]
    while True:
        started = time.time()
        try:
            with app.app_context():
                vehicles = Vehicle.query.all()
                by_user = {}
                live_ids = set()
                with _state_lock:
                    for v in vehicles:
                        live_ids.add(v.id)
                        st = _state.get(v.id)
                        if st is None or st["route"] is not ROUTES[(v.route_id or v.id) % len(ROUTES)]:
                            st = _state[v.id] = _init_state(v)
                        _step(v, st, interval)
                        pub = {k: st[k] for k in ("lat", "lng", "speed", "heading", "cabin_db", "signal", "place")}
                        pub["speed"] = round(pub["speed"], 1)
                        pub["odometer"] = round(st["odometer"], 1)
                        pub["route"] = st["route"]["name"]
                        pub["ducked"] = st["ducked_until"] > time.time()
                        by_user.setdefault(v.user_id, []).append(S.vehicle_payload(v, pub))
                        if tick % 15 == 0:  # persist last known position every ~30 s
                            v.latitude, v.longitude = st["lat"], st["lng"]
                            v.current_location = st["place"]
                            if S.device_online(v.id):
                                v.last_seen = datetime.now(timezone.utc)
                    for vid in list(_state):
                        if vid not in live_ids:
                            _state.pop(vid, None)
                if tick % 15 == 0:
                    db.session.commit()
                ts = datetime.now(timezone.utc).isoformat()
                for uid, rows in by_user.items():
                    S.emit_user(uid, "telemetry", {"ts": ts, "vehicles": rows})
                db.session.remove()
        except Exception as exc:  # never let the worker die
            app.logger.exception("telemetry worker: %s", exc)
        tick += 1
        time.sleep(max(0.2, interval - (time.time() - started)))


# ------------------------------------------------------------------ scheduler
def _schedule_matches(s, now):
    if s.repeat_days == "once":
        return s.start_time <= now < s.end_time
    if now < s.start_time.replace(hour=0, minute=0, second=0):
        return False
    wd = now.weekday()
    if s.repeat_days == "weekdays" and wd >= 5:
        return False
    if s.repeat_days == "weekends" and wd < 5:
        return False
    start, end = s.start_time.time(), s.end_time.time()
    t = now.time()
    return start <= t < end if start <= end else (t >= start or t < end)


_running_schedules = set()


def _scheduler_loop(app):
    while True:
        try:
            with app.app_context():
                now = datetime.now()  # schedules are entered in local wall-clock time
                for s in Schedule.query.filter_by(is_active=True).all():
                    active = _schedule_matches(s, now)
                    v, audio = s.vehicle, s.audio_file
                    if active and s.id not in _running_schedules and v and audio and v.status == "online":
                        _running_schedules.add(s.id)
                        s.last_run = datetime.now(timezone.utc)
                        s.run_count = (s.run_count or 0) + 1
                        S.play_on_vehicle(v, audio, None, source="schedule")
                        S.toast(v.user_id, "Schedule started", f"{s.title}: '{audio.original_name}' on {v.name}", "success")
                    elif not active and s.id in _running_schedules:
                        _running_schedules.discard(s.id)
                        if v and v.now_playing_file_id == s.audio_file_id:
                            S.stop_vehicle(v, v.user_id)
                        if s.repeat_days == "once" and now >= s.end_time:
                            s.is_active = False
                            db.session.commit()
                    elif s.repeat_days == "once" and now >= s.end_time:
                        s.is_active = False
                        db.session.commit()
                db.session.remove()
        except Exception as exc:
            app.logger.exception("scheduler worker: %s", exc)
        time.sleep(app.config["SCHEDULER_INTERVAL"])


def schedule_is_running(sched_id):
    return sched_id in _running_schedules


# ------------------------------------------------------------------ demo autopilot
def _demo_loop(app):
    from ml.inference import engine
    samples_dir = os.path.join(app.root_path, "ml", "samples")
    while True:
        time.sleep(app.config["DEMO_EVENT_INTERVAL"] * random.uniform(0.6, 1.3))
        if not DEMO["enabled"] or not DEMO["user_id"]:
            continue
        try:
            with app.app_context():
                vehicles = Vehicle.query.filter_by(user_id=DEMO["user_id"], status="online").all()
                files = [f for f in os.listdir(samples_dir) if f.endswith(".wav")] if os.path.isdir(samples_dir) else []
                if not vehicles or not files:
                    continue
                v = random.choice(vehicles)
                clip = random.choice(files)
                result = engine.classify_event(os.path.join(samples_dir, clip))
                result["sample"] = clip
                if result["policy"]["action"] == "duck_audio":
                    mark_ducked(v.id, app.config["DUCK_SECONDS"])
                S.process_detection(v.user_id, result, vehicle=v, source="simulator", telem=telemetry_for(v.id))
                db.session.remove()
        except Exception as exc:
            app.logger.exception("demo worker: %s", exc)


def mark_ducked(vehicle_id, seconds):
    with _state_lock:
        if vehicle_id in _state:
            _state[vehicle_id]["ducked_until"] = time.time() + seconds


# ------------------------------------------------------------------ socket handlers
def _vehicle_for_sid(sid):
    for vid, sids in S.DEVICE_SESSIONS.items():
        if sid in sids:
            return vid
    return None


@socketio.on("connect")
def on_connect(auth=None):
    token = (auth or {}).get("device_token") if isinstance(auth, dict) else None
    token = token or request.args.get("device_token")
    if token:
        v = Vehicle.query.filter_by(device_token=token).first()
        if not v:
            return False
        join_room(f"vehicle_{v.id}")
        S.DEVICE_SESSIONS.setdefault(v.id, set()).add(request.sid)
        v.last_seen = datetime.now(timezone.utc)
        db.session.commit()
        sync = {"type": "sync", "volume": v.volume, "status": v.status, "name": v.name}
        if v.now_playing_file_id:
            audio = db.session.get(AudioFile, v.now_playing_file_id)
            if audio:
                sync.update({"track": audio.original_name, "url": S.audio_url_for_device(v, audio), "file_id": audio.id})
        socketio.emit("command", sync, to=request.sid)
        S.emit_user(v.user_id, "device_presence", {"vehicle_id": v.id, "name": v.name, "online": True})
        return True
    if current_user.is_authenticated:
        join_room(f"user_{current_user.id}")
        return True
    return False


@socketio.on("disconnect")
def on_disconnect(*_):
    vid = _vehicle_for_sid(request.sid)
    if vid is None:
        return
    S.DEVICE_SESSIONS[vid].discard(request.sid)
    if not S.DEVICE_SESSIONS[vid]:
        v = db.session.get(Vehicle, vid)
        if v:
            S.emit_user(v.user_id, "device_presence", {"vehicle_id": v.id, "name": v.name, "online": False})


@socketio.on("device_state")
def on_device_state(data):
    vid = _vehicle_for_sid(request.sid)
    if vid is None:
        return
    v = db.session.get(Vehicle, vid)
    if v:
        data = dict(data or {})
        data["vehicle_id"] = vid
        S.emit_user(v.user_id, "device_state", data)
        if data.get("ended") and v.now_playing_file_id:
            v.now_playing, v.now_playing_file_id = "Nothing", None
            db.session.commit()
            S.emit_user(v.user_id, "vehicle_update", S.vehicle_payload(v))


@socketio.on("device_ack")
def on_device_ack(data):
    vid = _vehicle_for_sid(request.sid)
    alert = db.session.get(EmergencyAlert, int((data or {}).get("alert_id", 0)))
    if vid is None or alert is None:
        return
    alert.acknowledged = (alert.acknowledged or 0) + 1
    db.session.commit()
    v = db.session.get(Vehicle, vid)
    S.emit_user(alert.user_id, "alert_ack", {"alert_id": alert.id, "acknowledged": alert.acknowledged,
                                             "vehicle": v.name if v else vid})


def start_workers(app):
    global _started
    if _started:
        return
    _started = True
    for target in (_telemetry_loop, _scheduler_loop, _demo_loop):
        threading.Thread(target=target, args=(app,), daemon=True, name=target.__name__).start()
