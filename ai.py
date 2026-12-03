import os
import uuid

from flask import Blueprint, render_template, request, jsonify, send_from_directory, current_app, abort
from flask_login import login_required, current_user

from models import db, Vehicle, AcousticEvent
from ml import features as F
from ml.inference import engine, load_metrics
import realtime as RT
import services as S

ai_bp = Blueprint("ai", __name__)


def _samples_dir():
    return os.path.join(current_app.root_path, "ml", "samples")


def run_detection(path, vehicle=None, source="upload", sample=None):
    result = engine.classify_event(path)
    if sample:
        result["sample"] = sample
    if vehicle is not None and result["policy"]["action"] == "duck_audio" and result["confidence"] >= 0.5:
        RT.mark_ducked(vehicle.id, current_app.config["DUCK_SECONDS"])
    owner = vehicle.user_id if vehicle is not None else current_user.id
    ev, payload = S.process_detection(owner, result, vehicle=vehicle, source=source,
                                      telem=RT.telemetry_for(vehicle.id) if vehicle else None)
    result["event"] = payload
    return result


@ai_bp.route("/ai")
@login_required
def lab():
    metrics = load_metrics()
    vehicles = Vehicle.query.filter_by(user_id=current_user.id).order_by(Vehicle.name).all()
    samples = sorted(f for f in os.listdir(_samples_dir()) if f.endswith(".wav")) if os.path.isdir(_samples_dir()) else []
    history = (AcousticEvent.query.filter_by(user_id=current_user.id)
               .order_by(AcousticEvent.created_at.desc()).limit(25).all())
    lat = [h.latency_ms for h in history if h.latency_ms and h.latency_ms < 1000]  # skip first (warm-up) call
    e2e_ms = sorted(lat)[len(lat) // 2] if lat else None
    return render_template("ai_lab.html", metrics=metrics, vehicles=vehicles, samples=samples, history=history, e2e_ms=e2e_ms,
                           policy=F.CLASS_POLICY, demo=RT.DEMO, engine_ready=engine.ready,
                           engine_error=engine.error)


@ai_bp.route("/api/ai/status")
@login_required
def status():
    return jsonify({"ready": engine.ready, "error": engine.error, "model": (engine.deploy or {}).get("model"),
                    "autopilot": RT.DEMO["enabled"] and RT.DEMO["user_id"] == current_user.id})


@ai_bp.route("/api/ai/classify", methods=["POST"])
@login_required
def classify():
    vehicle = None
    vid = request.form.get("vehicle_id") or (request.get_json(silent=True) or {}).get("vehicle_id")
    if vid:
        vehicle = Vehicle.query.get_or_404(int(vid))
        if vehicle.user_id != current_user.id:
            abort(403)
    sample = request.form.get("sample") or (request.get_json(silent=True) or {}).get("sample")
    try:
        if sample:
            name = os.path.basename(sample)
            path = os.path.join(_samples_dir(), name)
            if not os.path.exists(path):
                return jsonify({"error": "unknown sample"}), 404
            return jsonify(run_detection(path, vehicle, source="sample", sample=name))
        f = request.files.get("audio")
        if not f or not f.filename:
            return jsonify({"error": "Attach an audio clip"}), 400
        ext = (f.filename.rsplit(".", 1)[-1] or "wav").lower()
        if ext not in current_app.config["ALLOWED_AUDIO_EXTENSIONS"]:
            return jsonify({"error": "Unsupported file type"}), 400
        path = os.path.join(current_app.config["DETECTION_FOLDER"], f"{uuid.uuid4().hex}.{ext}")
        f.save(path)
        source = request.form.get("source", "upload")
        return jsonify(run_detection(path, vehicle, source="mic" if source == "mic" else "upload"))
    except RuntimeError as exc:
        return jsonify({"error": str(exc)}), 503
    except Exception as exc:
        current_app.logger.exception("classification failed")
        return jsonify({"error": f"Could not analyse this clip: {exc}"}), 422


@ai_bp.route("/api/ai/autopilot", methods=["POST"])
@login_required
@S.role_required("admin", "operator")
def autopilot():
    on = bool((request.get_json(silent=True) or {}).get("enabled"))
    RT.DEMO["enabled"] = on
    RT.DEMO["user_id"] = current_user.id if on else None
    S.log_activity(current_user.id, f"Live road-event simulation {'enabled' if on else 'disabled'}", kind="ai")
    return jsonify({"enabled": on})


@ai_bp.route("/ai/samples/<path:name>")
@login_required
def sample_audio(name):
    return send_from_directory(_samples_dir(), os.path.basename(name))


@ai_bp.route("/ai/artifacts/<path:name>")
@login_required
def artifact(name):
    if not name.endswith(".png"):
        abort(404)
    return send_from_directory(F.ARTIFACT_DIR, os.path.basename(name))
