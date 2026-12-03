from datetime import datetime, timedelta, timezone
from flask import Blueprint, render_template, jsonify, current_app
from flask_login import login_required, current_user
from sqlalchemy import func

from models import Vehicle, AudioFile, Schedule, ActivityLog, EmergencyAlert, AcousticEvent, PlaybackEvent
from realtime import telemetry_for, ROUTES
import services as S

fleet_bp = Blueprint("fleet", __name__)


def _fleet_snapshot():
    vehicles = Vehicle.query.filter_by(user_id=current_user.id).order_by(Vehicle.name).all()
    return vehicles, [S.vehicle_payload(v, telemetry_for(v.id)) for v in vehicles]


@fleet_bp.route("/dashboard")
@login_required
def dashboard():
    vehicles, snapshot = _fleet_snapshot()
    since = datetime.now(timezone.utc) - timedelta(hours=24)
    audio_files = AudioFile.query.filter_by(user_id=current_user.id).order_by(AudioFile.original_name).all()
    ctx = dict(
        vehicles=vehicles,
        snapshot=snapshot,
        tokens={v.id: v.device_token for v in vehicles},
        audio_files=audio_files,
        audio_count=len(audio_files),
        schedule_count=Schedule.query.join(AudioFile).filter(AudioFile.user_id == current_user.id,
                                                             Schedule.is_active.is_(True)).count(),
        online=sum(1 for v in vehicles if v.status == "online"),
        total_vehicles=len(vehicles),
        detections_24h=AcousticEvent.query.filter(AcousticEvent.user_id == current_user.id,
                                                  AcousticEvent.created_at >= since).count(),
        plays_24h=PlaybackEvent.query.join(Vehicle).filter(Vehicle.user_id == current_user.id,
                                                           PlaybackEvent.started_at >= since).count(),
        active_alerts=EmergencyAlert.query.filter_by(user_id=current_user.id, is_active=True).count(),
        recent_logs=ActivityLog.query.filter_by(user_id=current_user.id).order_by(ActivityLog.timestamp.desc()).limit(14).all(),
        recent_detections=AcousticEvent.query.filter_by(user_id=current_user.id).order_by(AcousticEvent.created_at.desc()).limit(6).all(),
        map_center=current_app.config["MAP_CENTER"],
        routes=ROUTES,
    )
    return render_template("dashboard.html", **ctx)


@fleet_bp.route("/emergency")
@login_required
def emergency_page():
    vehicles = Vehicle.query.filter_by(user_id=current_user.id).all()
    alerts = (EmergencyAlert.query.filter((EmergencyAlert.user_id == current_user.id) | (EmergencyAlert.user_id.is_(None)))
              .order_by(EmergencyAlert.created_at.desc()).limit(25).all())
    connected = sum(1 for v in vehicles if S.device_online(v.id))
    return render_template("emergency.html", vehicles=vehicles, alerts=alerts, connected=connected)


@fleet_bp.route("/api/dashboard/stats")
@login_required
def dashboard_stats():
    vehicles, snapshot = _fleet_snapshot()
    return jsonify({
        "total_vehicles": len(vehicles),
        "online": sum(1 for v in vehicles if v.status == "online"),
        "offline": sum(1 for v in vehicles if v.status != "online"),
        "audio_files": AudioFile.query.filter_by(user_id=current_user.id).count(),
        "schedules": Schedule.query.join(AudioFile).filter(AudioFile.user_id == current_user.id).count(),
        "vehicles": snapshot,
    })


@fleet_bp.route("/api/fleet/heatmap")
@login_required
def detection_points():
    rows = (AcousticEvent.query.filter(AcousticEvent.user_id == current_user.id, AcousticEvent.latitude.isnot(None))
            .order_by(AcousticEvent.created_at.desc()).limit(200).all())
    return jsonify([{"lat": r.latitude, "lng": r.longitude, "label": r.label, "severity": r.severity} for r in rows])
