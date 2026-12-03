"""In-vehicle head unit. Authenticates with the vehicle's device key (not a user login),
exactly like a real IoT client, and talks to the platform over WebSockets."""
import os
import uuid

from flask import Blueprint, render_template, send_from_directory, abort, request, jsonify, current_app

from config import Config
from models import Vehicle, AudioFile

device_bp = Blueprint("device", __name__)


def _vehicle(token):
    v = Vehicle.query.filter_by(device_token=token).first()
    if not v:
        abort(404)
    return v


@device_bp.route("/device/<token>")
def head_unit(token):
    v = _vehicle(token)
    samples_dir = os.path.join(current_app.root_path, "ml", "samples")
    samples = sorted(f for f in os.listdir(samples_dir) if f.endswith(".wav")) if os.path.isdir(samples_dir) else []
    return render_template("device.html", vehicle=v, samples=samples)


@device_bp.route("/device/<token>/audio/<int:file_id>")
def device_audio(token, file_id):
    v = _vehicle(token)
    audio = AudioFile.query.get_or_404(file_id)
    if audio.user_id != v.user_id:
        abort(403)
    return send_from_directory(Config.UPLOAD_FOLDER, audio.filename)


@device_bp.route("/device/<token>/sample/<name>")
def device_sample(token, name):
    _vehicle(token)
    return send_from_directory(os.path.join(current_app.root_path, "ml", "samples"), os.path.basename(name))


@device_bp.route("/device/<token>/detect", methods=["POST"])
def device_detect(token):
    """Cabin microphone clip uploaded by the head unit -> live ML pipeline."""
    from ai import run_detection
    v = _vehicle(token)
    try:
        sample = request.form.get("sample")
        if sample:
            path = os.path.join(current_app.root_path, "ml", "samples", os.path.basename(sample))
            if not os.path.exists(path):
                abort(404)
            return jsonify(run_detection(path, v, source="device", sample=os.path.basename(sample)))
        f = request.files.get("audio")
        if not f:
            return jsonify({"error": "no audio"}), 400
        path = os.path.join(current_app.config["DETECTION_FOLDER"], f"{uuid.uuid4().hex}.wav")
        f.save(path)
        return jsonify(run_detection(path, v, source="mic"))
    except RuntimeError as exc:
        return jsonify({"error": str(exc)}), 503
