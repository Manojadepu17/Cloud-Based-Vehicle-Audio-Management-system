"""Domain actions shared by HTTP routes, socket handlers and background workers.
Every state change is persisted and then pushed to connected clients in real time."""
import json
from functools import wraps
from datetime import datetime, timezone

from flask import url_for, jsonify, flash, redirect, request
from flask_login import current_user

from extensions import socketio
from models import db, Vehicle, AudioFile, ActivityLog, EmergencyAlert, AcousticEvent, PlaybackEvent

DEVICE_SESSIONS = {}  # vehicle_id -> set(socket sid)


# ------------------------------------------------------------------ helpers
def emit_user(user_id, event, data):
    socketio.emit(event, data, to=f"user_{user_id}")


def emit_vehicle(vehicle_id, event, data):
    socketio.emit(event, data, to=f"vehicle_{vehicle_id}")


def device_online(vehicle_id):
    return bool(DEVICE_SESSIONS.get(vehicle_id))


def toast(user_id, title, message="", level="info"):
    emit_user(user_id, "toast", {"title": title, "message": message, "level": level})


def log_activity(user_id, action, kind="info", details="", commit=True):
    entry = ActivityLog(action=action, user_id=user_id, kind=kind, details=details)
    db.session.add(entry)
    if commit:
        db.session.commit()
    if user_id:
        emit_user(user_id, "activity", {"action": action, "kind": kind,
                                        "time": datetime.now(timezone.utc).isoformat()})
    return entry


def role_required(*roles):
    """Block read-only users from mutating endpoints (JSON or form)."""
    def deco(fn):
        @wraps(fn)
        def wrapper(*a, **kw):
            if current_user.role not in roles:
                if request.is_json or request.path.startswith("/api/"):
                    return jsonify({"error": "Your role is read-only"}), 403
                flash("Your account is read-only. Ask an admin for operator access.", "danger")
                return redirect(request.referrer or url_for("fleet.dashboard"))
            return fn(*a, **kw)
        return wrapper
    return deco


def audio_url_for_device(vehicle, audio):
    # plain path (not url_for) so background workers can build it outside a request
    return f"/device/{vehicle.device_token}/audio/{audio.id}"


def fmt_duration(seconds):
    seconds = int(round(seconds or 0))
    return f"{seconds // 60}:{seconds % 60:02d}"


# ------------------------------------------------------------------ playback
def play_on_vehicle(vehicle, audio, user_id, source="manual"):
    vehicle.now_playing = audio.original_name
    vehicle.now_playing_file_id = audio.id
    audio.play_count = (audio.play_count or 0) + 1
    db.session.add(PlaybackEvent(vehicle_id=vehicle.id, audio_file_id=audio.id, user_id=user_id,
                                 track_name=audio.original_name, category=audio.category, source=source))
    db.session.commit()
    emit_vehicle(vehicle.id, "command", {
        "type": "play", "track": audio.original_name, "file_id": audio.id, "category": audio.category,
        "url": audio_url_for_device(vehicle, audio), "volume": vehicle.volume, "source": source,
    })
    emit_user(vehicle.user_id, "vehicle_update", vehicle_payload(vehicle))
    verb = "Scheduled playback" if source == "schedule" else "Playing"
    log_activity(user_id or vehicle.user_id, f"{verb} '{audio.original_name}' on {vehicle.name}", kind="playback")


def stop_vehicle(vehicle, user_id):
    vehicle.now_playing = "Nothing"
    vehicle.now_playing_file_id = None
    db.session.commit()
    emit_vehicle(vehicle.id, "command", {"type": "stop"})
    emit_user(vehicle.user_id, "vehicle_update", vehicle_payload(vehicle))
    log_activity(user_id, f"Stopped playback on {vehicle.name}", kind="playback")


def set_volume(vehicle, volume):
    vehicle.volume = max(0, min(100, int(volume)))
    db.session.commit()
    emit_vehicle(vehicle.id, "command", {"type": "volume", "volume": vehicle.volume})
    emit_user(vehicle.user_id, "vehicle_update", vehicle_payload(vehicle))


def vehicle_payload(v, telem=None):
    d = {
        "id": v.id, "name": v.name, "registration_no": v.registration_no, "type": v.vehicle_type,
        "status": v.status, "volume": v.volume, "now_playing": v.now_playing, "location": v.current_location,
        "driver": v.driver_name, "lat": v.latitude, "lng": v.longitude, "device_online": device_online(v.id),
    }
    if telem:
        d.update(telem)
    return d


# ------------------------------------------------------------------ emergency
def send_emergency(user_id, title, message, severity="high", vehicle_id=None, source="manual"):
    q = Vehicle.query.filter_by(user_id=user_id)
    if vehicle_id:
        q = q.filter_by(id=vehicle_id)
    targets = q.all()
    alert = EmergencyAlert(title=title, message=message, severity=severity, source=source, user_id=user_id,
                           target="all" if not vehicle_id else str(vehicle_id), vehicle_id=vehicle_id,
                           delivered=sum(1 for v in targets if device_online(v.id)))
    db.session.add(alert)
    db.session.commit()
    payload = {"type": "emergency", "alert_id": alert.id, "title": title, "message": message, "severity": severity}
    for v in targets:
        emit_vehicle(v.id, "command", payload)
    emit_user(user_id, "alert", {"id": alert.id, "title": title, "message": message, "severity": severity,
                                 "delivered": alert.delivered, "targets": len(targets), "source": source})
    log_activity(user_id, f"Emergency alert: {title}", kind="alert", details=message)
    return alert


# ------------------------------------------------------------------ AI detections
def process_detection(user_id, result, vehicle=None, source="upload", telem=None):
    """Persist a detection and execute its safety policy."""
    policy = result["policy"]
    action = "none"
    if vehicle is not None and policy["action"] == "duck_audio" and result["confidence"] >= 0.5:
        action = "audio_ducked"
        emit_vehicle(vehicle.id, "command", {"type": "duck", "seconds": 12, "reason": policy["label"]})
    elif vehicle is not None and policy["action"] == "security_alert" and result["confidence"] >= 0.5:
        action = "security_alert"
        emit_vehicle(vehicle.id, "command", {"type": "security", "reason": policy["label"]})
    elif policy["action"] == "notify":
        action = "operator_notified"

    ev = AcousticEvent(
        vehicle_id=vehicle.id if vehicle else None, user_id=user_id, label=result["label"],
        confidence=result["confidence"], severity=policy["severity"], action_taken=action,
        probabilities=json.dumps(result["probabilities"]), source=source, latency_ms=result["latency_ms"],
        latitude=(telem or {}).get("lat", vehicle.latitude if vehicle else None),
        longitude=(telem or {}).get("lng", vehicle.longitude if vehicle else None),
    )
    db.session.add(ev)
    db.session.commit()
    where = f" on {vehicle.name}" if vehicle else ""
    payload = {
        "id": ev.id, "label": ev.label, "title": policy["label"], "confidence": ev.confidence,
        "severity": ev.severity, "action": action, "vehicle_id": ev.vehicle_id,
        "vehicle": vehicle.name if vehicle else None, "lat": ev.latitude, "lng": ev.longitude,
        "source": source, "latency_ms": ev.latency_ms, "time": datetime.now(timezone.utc).isoformat(),
    }
    emit_user(user_id, "detection", payload)
    if policy["severity"] != "info":
        log_activity(user_id, f"AI detected {policy['label'].lower()}{where} ({ev.confidence:.0%})", kind="ai",
                     details=action)
    return ev, payload
