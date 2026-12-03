from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

from flask import Blueprint, render_template, jsonify
from flask_login import login_required, current_user

from models import Vehicle, AudioFile, PlaybackEvent, AcousticEvent, EmergencyAlert

analytics_bp = Blueprint("analytics", __name__)


def _local_day(dt):
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone().strftime("%d %b")


@analytics_bp.route("/analytics")
@login_required
def page():
    return render_template("analytics.html")


@analytics_bp.route("/api/analytics")
@login_required
def data():
    uid = current_user.id
    days = 14
    since = datetime.now(timezone.utc) - timedelta(days=days)
    labels = [(datetime.now().astimezone() - timedelta(days=i)).strftime("%d %b") for i in range(days - 1, -1, -1)]

    plays = (PlaybackEvent.query.join(Vehicle).filter(Vehicle.user_id == uid, PlaybackEvent.started_at >= since).all())
    dets = AcousticEvent.query.filter(AcousticEvent.user_id == uid, AcousticEvent.created_at >= since).all()
    alerts = EmergencyAlert.query.filter(EmergencyAlert.user_id == uid, EmergencyAlert.created_at >= since).all()

    plays_by_day = Counter(_local_day(p.started_at) for p in plays)
    dets_by_day = Counter(_local_day(d.created_at) for d in dets)
    alerts_by_day = Counter(_local_day(a.created_at) for a in alerts)

    per_vehicle = defaultdict(lambda: {"plays": 0, "detections": 0})
    for p in plays:
        per_vehicle[p.vehicle.name]["plays"] += 1
    for d in dets:
        if d.vehicle:
            per_vehicle[d.vehicle.name]["detections"] += 1

    hours = Counter()
    for p in plays:
        t = p.started_at if p.started_at.tzinfo else p.started_at.replace(tzinfo=timezone.utc)
        hours[t.astimezone().hour] += 1

    top_tracks = (AudioFile.query.filter_by(user_id=uid).filter(AudioFile.play_count > 0)
                  .order_by(AudioFile.play_count.desc()).limit(8).all())
    lib = Counter(a.category for a in AudioFile.query.filter_by(user_id=uid).all())
    acks = [a.acknowledged / a.delivered for a in alerts if a.delivered]

    return jsonify({
        "days": labels,
        "plays_by_day": [plays_by_day.get(d, 0) for d in labels],
        "detections_by_day": [dets_by_day.get(d, 0) for d in labels],
        "alerts_by_day": [alerts_by_day.get(d, 0) for d in labels],
        "category_plays": Counter(p.category for p in plays),
        "source_plays": Counter(p.source for p in plays),
        "library": lib,
        "detections_by_label": Counter(d.label for d in dets),
        "detections_by_severity": Counter(d.severity for d in dets),
        "hours": [hours.get(h, 0) for h in range(24)],
        "per_vehicle": per_vehicle,
        "top_tracks": [{"name": t.original_name, "plays": t.play_count, "category": t.category} for t in top_tracks],
        "kpi": {
            "plays": len(plays),
            "detections": len(dets),
            "critical": sum(1 for d in dets if d.severity == "critical"),
            "alerts": len(alerts),
            "ack_rate": round(100 * sum(acks) / len(acks)) if acks else None,
            "avg_latency": round(sum(d.latency_ms for d in dets) / len(dets)) if dets else None,
            "ducked": sum(1 for d in dets if d.action_taken == "audio_ducked"),
        },
    })
