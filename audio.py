import os
import json
import uuid
import threading
from datetime import datetime, timezone

from flask import (Blueprint, render_template, redirect, url_for, flash, request, send_from_directory,
                   jsonify, abort, current_app)
from flask_login import login_required, current_user
from werkzeug.utils import secure_filename

from models import db, AudioFile, Schedule, Vehicle, EmergencyAlert
from config import Config
from realtime import schedule_is_running
import services as S

audio_bp = Blueprint("audio", __name__)
CATEGORIES = ["music", "announcement", "emergency", "general"]


def allowed_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in Config.ALLOWED_AUDIO_EXTENSIONS


def _own_audio(file_id):
    a = AudioFile.query.get_or_404(file_id)
    if a.user_id != current_user.id:
        abort(403)
    return a


def _tag_in_background(app, audio_id, path, auto_category):
    """Run YAMNet on the new upload without blocking the request, then push the result live."""
    from ml.inference import engine
    with app.app_context():
        try:
            res = engine.auto_tag(path)
        except Exception as exc:
            app.logger.warning("auto-tag failed: %s", exc)
            res = None
        audio = db.session.get(AudioFile, audio_id)
        if audio is None:
            return
        if res:
            audio.duration_seconds = res["duration"]
            audio.duration = S.fmt_duration(res["duration"])
            audio.ai_category = res["category"]
            audio.ai_confidence = res["confidence"]
            audio.ai_tags = json.dumps(res["tags"])
            if auto_category:
                audio.category = res["category"]
        else:
            try:
                import soundfile as sf
                audio.duration_seconds = float(sf.info(path).duration)
                audio.duration = S.fmt_duration(audio.duration_seconds)
            except Exception:
                pass
            if auto_category:
                audio.category = "general"
        db.session.commit()
        S.emit_user(audio.user_id, "audio_tagged", {
            "id": audio.id, "name": audio.original_name, "category": audio.category,
            "ai_category": audio.ai_category, "ai_confidence": audio.ai_confidence,
            "tags": audio.tags, "duration": audio.duration,
        })
        if res:
            S.toast(audio.user_id, "AI tagged your upload",
                    f"'{audio.original_name}' looks like {res['category']} ({res['confidence']:.0%})", "info")
        db.session.remove()


def backfill_tags(app):
    """Tag library files that were uploaded before the AI engine existed."""
    with app.app_context():
        pending = [(a.id, os.path.join(Config.UPLOAD_FOLDER, a.filename))
                   for a in AudioFile.query.filter(AudioFile.ai_category.is_(None)).all()]
        db.session.remove()
    for audio_id, path in pending:
        if os.path.exists(path):
            _tag_in_background(app, audio_id, path, auto_category=False)


@audio_bp.route("/audio")
@login_required
def list_audio():
    files = AudioFile.query.filter_by(user_id=current_user.id).order_by(AudioFile.uploaded_at.desc()).all()
    vehicles = Vehicle.query.filter_by(user_id=current_user.id).order_by(Vehicle.name).all()
    return render_template("audio.html", files=files, vehicles=vehicles, categories=CATEGORIES)


@audio_bp.route("/audio/upload", methods=["GET", "POST"])
@login_required
@S.role_required("admin", "operator")
def upload_audio():
    if request.method == "POST":
        uploads = [f for f in request.files.getlist("audio_file") if f and f.filename]
        category = request.form.get("category", "auto")
        if not uploads:
            flash("No file selected.", "danger")
            return redirect(request.url)
        saved = 0
        for file in uploads:
            if not allowed_file(file.filename):
                flash(f"'{file.filename}' skipped - supported: mp3, wav, ogg, flac, aac, m4a", "danger")
                continue
            original_name = secure_filename(file.filename) or "audio"
            ext = original_name.rsplit(".", 1)[1].lower()
            unique_name = f"{uuid.uuid4().hex}.{ext}"
            filepath = os.path.join(Config.UPLOAD_FOLDER, unique_name)
            file.save(filepath)
            audio = AudioFile(filename=unique_name, original_name=file.filename, file_size=os.path.getsize(filepath),
                              category="general" if category == "auto" else category, user_id=current_user.id)
            db.session.add(audio)
            db.session.commit()
            threading.Thread(target=_tag_in_background, daemon=True,
                             args=(current_app._get_current_object(), audio.id, filepath, category == "auto")).start()
            S.log_activity(current_user.id, f"Uploaded audio: {file.filename}", kind="info", commit=True)
            saved += 1
        if saved:
            flash(f"{saved} file(s) uploaded. AI is analysing them now - results appear live.", "success")
        return redirect(url_for("audio.list_audio"))
    return render_template("upload_audio.html", categories=CATEGORIES)


@audio_bp.route("/audio/<int:file_id>/category", methods=["POST"])
@login_required
@S.role_required("admin", "operator")
def set_category(file_id):
    audio = _own_audio(file_id)
    cat = (request.get_json(silent=True) or {}).get("category")
    if cat not in CATEGORIES:
        return jsonify({"error": "invalid category"}), 400
    audio.category = cat
    db.session.commit()
    return jsonify({"status": "ok", "category": cat})


@audio_bp.route("/audio/<int:file_id>/delete", methods=["POST"])
@login_required
@S.role_required("admin", "operator")
def delete_audio(file_id):
    audio = _own_audio(file_id)
    filepath = os.path.join(Config.UPLOAD_FOLDER, audio.filename)
    if os.path.exists(filepath):
        os.remove(filepath)
    name = audio.original_name
    for v in Vehicle.query.filter_by(now_playing_file_id=audio.id).all():
        v.now_playing, v.now_playing_file_id = "Nothing", None
    db.session.delete(audio)
    db.session.commit()
    S.log_activity(current_user.id, f"Deleted audio: {name}")
    flash(f"'{name}' deleted.", "warning")
    return redirect(url_for("audio.list_audio"))


@audio_bp.route("/audio/play/<int:file_id>")
@login_required
def play_audio(file_id):
    audio = _own_audio(file_id)
    return send_from_directory(Config.UPLOAD_FOLDER, audio.filename)


# ------------------------------------------------------------------ schedules
@audio_bp.route("/audio/schedule", methods=["GET", "POST"])
@login_required
def schedule_audio():
    files = AudioFile.query.filter_by(user_id=current_user.id).all()
    vehicles = Vehicle.query.filter_by(user_id=current_user.id).all()
    if request.method == "POST":
        if not current_user.can_control:
            flash("Your account is read-only.", "danger")
            return redirect(request.url)
        title = request.form.get("title", "").strip()
        start = request.form.get("start_time")
        end = request.form.get("end_time")
        repeat = request.form.get("repeat_days", "daily")
        audio = db.session.get(AudioFile, int(request.form.get("audio_file_id") or 0))
        vehicle_ids = request.form.getlist("vehicle_id")
        targets = [v for v in vehicles if str(v.id) in vehicle_ids]
        if not title or not start or not end or not audio or audio.user_id != current_user.id or not targets:
            flash("Title, audio file, at least one vehicle and both times are required.", "danger")
        else:
            st, en = datetime.fromisoformat(start), datetime.fromisoformat(end)
            if repeat == "once" and en <= st:
                flash("End time must be after the start time.", "danger")
                return redirect(request.url)
            for v in targets:
                db.session.add(Schedule(title=title, audio_file_id=audio.id, vehicle_id=v.id,
                                        start_time=st, end_time=en, repeat_days=repeat))
            db.session.commit()
            S.log_activity(current_user.id, f"Scheduled '{title}' on {len(targets)} vehicle(s)", kind="playback")
            flash(f"Schedule '{title}' created for {len(targets)} vehicle(s). The scheduler will fire it automatically.",
                  "success")
            return redirect(url_for("audio.schedule_audio"))
    schedules = (Schedule.query.join(AudioFile).filter(AudioFile.user_id == current_user.id)
                 .order_by(Schedule.start_time).all())
    return render_template("schedule.html", files=files, vehicles=vehicles, schedules=schedules,
                           is_running=schedule_is_running, now=datetime.now())


def _own_schedule(sched_id):
    s = Schedule.query.get_or_404(sched_id)
    if s.audio_file.user_id != current_user.id:
        abort(403)
    return s


@audio_bp.route("/audio/schedule/<int:sched_id>/toggle", methods=["POST"])
@login_required
@S.role_required("admin", "operator")
def toggle_schedule(sched_id):
    s = _own_schedule(sched_id)
    s.is_active = not s.is_active
    db.session.commit()
    flash(f"Schedule '{s.title}' {'resumed' if s.is_active else 'paused'}.", "info")
    return redirect(url_for("audio.schedule_audio"))


@audio_bp.route("/audio/schedule/<int:sched_id>/delete", methods=["POST"])
@login_required
@S.role_required("admin", "operator")
def delete_schedule(sched_id):
    s = _own_schedule(sched_id)
    db.session.delete(s)
    db.session.commit()
    flash("Schedule removed.", "warning")
    return redirect(url_for("audio.schedule_audio"))


# ------------------------------------------------------------------ remote control API
def _own_vehicle(vehicle_id):
    v = Vehicle.query.get_or_404(vehicle_id)
    if v.user_id != current_user.id:
        abort(403)
    return v


@audio_bp.route("/api/vehicles/<int:vehicle_id>/play", methods=["POST"])
@login_required
@S.role_required("admin", "operator")
def remote_play(vehicle_id):
    vehicle = _own_vehicle(vehicle_id)
    data = request.get_json(silent=True) or {}
    audio = db.session.get(AudioFile, int(data.get("file_id") or 0))
    if not audio or audio.user_id != current_user.id:
        return jsonify({"error": "Choose a track from your library"}), 400
    if vehicle.status != "online":
        return jsonify({"error": f"{vehicle.name} is {vehicle.status}"}), 409
    S.play_on_vehicle(vehicle, audio, current_user.id)
    return jsonify({"status": "playing", "track": audio.original_name, "device_online": S.device_online(vehicle.id)})


@audio_bp.route("/api/fleet/play", methods=["POST"])
@login_required
@S.role_required("admin", "operator")
def fleet_play():
    data = request.get_json(silent=True) or {}
    audio = db.session.get(AudioFile, int(data.get("file_id") or 0))
    if not audio or audio.user_id != current_user.id:
        return jsonify({"error": "Choose a track"}), 400
    ids = data.get("vehicle_ids") or []
    q = Vehicle.query.filter_by(user_id=current_user.id, status="online")
    vehicles = q.filter(Vehicle.id.in_(ids)).all() if ids else q.all()
    for v in vehicles:
        S.play_on_vehicle(v, audio, current_user.id)
    return jsonify({"status": "playing", "vehicles": len(vehicles)})


@audio_bp.route("/api/vehicles/<int:vehicle_id>/stop", methods=["POST"])
@login_required
@S.role_required("admin", "operator")
def remote_stop(vehicle_id):
    S.stop_vehicle(_own_vehicle(vehicle_id), current_user.id)
    return jsonify({"status": "stopped"})


@audio_bp.route("/api/emergency", methods=["POST"])
@login_required
@S.role_required("admin", "operator")
def send_emergency():
    data = request.get_json(silent=True) or {}
    title = (data.get("title") or "EMERGENCY").strip()[:150]
    message = (data.get("message") or "").strip()
    severity = data.get("severity") if data.get("severity") in ("critical", "high", "medium") else "high"
    vehicle_id = data.get("vehicle_id")
    if vehicle_id:
        _own_vehicle(int(vehicle_id))
    if not message:
        return jsonify({"error": "Message is required"}), 400
    alert = S.send_emergency(current_user.id, title, message, severity, int(vehicle_id) if vehicle_id else None)
    return jsonify({"status": "alert_sent", "id": alert.id, "title": title, "delivered": alert.delivered})


@audio_bp.route("/api/alerts/<int:alert_id>/resolve", methods=["POST"])
@login_required
@S.role_required("admin", "operator")
def resolve_alert(alert_id):
    alert = EmergencyAlert.query.get_or_404(alert_id)
    if alert.user_id not in (None, current_user.id):
        abort(403)
    alert.is_active = False
    alert.resolved_at = datetime.now(timezone.utc)
    db.session.commit()
    q = Vehicle.query.filter_by(user_id=current_user.id)
    if alert.vehicle_id:
        q = q.filter_by(id=alert.vehicle_id)
    for v in q.all():
        S.emit_vehicle(v.id, "command", {"type": "all_clear", "alert_id": alert.id})
    S.log_activity(current_user.id, f"Resolved alert: {alert.title}", kind="alert")
    return jsonify({"status": "resolved"})
