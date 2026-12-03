import json
import secrets
from datetime import datetime, timezone
from flask_sqlalchemy import SQLAlchemy
from flask_login import UserMixin
from werkzeug.security import generate_password_hash, check_password_hash

db = SQLAlchemy()


def utcnow():
    return datetime.now(timezone.utc)


class User(UserMixin, db.Model):
    __tablename__ = "users"
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password_hash = db.Column(db.String(256), nullable=False)
    role = db.Column(db.String(20), default="operator")  # admin / operator / viewer
    is_active_user = db.Column(db.Boolean, default=True)
    last_login = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=utcnow)
    vehicles = db.relationship("Vehicle", backref="owner", lazy=True)
    audio_files = db.relationship("AudioFile", backref="uploader", lazy=True)

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

    @property
    def can_control(self):
        return self.role in ("admin", "operator")


class Vehicle(db.Model):
    __tablename__ = "vehicles"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    registration_no = db.Column(db.String(50), unique=True, nullable=False)
    vehicle_type = db.Column(db.String(30), default="car")  # car / bus / truck / bike
    status = db.Column(db.String(20), default="online")  # online / offline / maintenance
    current_location = db.Column(db.String(200), default="Unknown")
    volume = db.Column(db.Integer, default=50)  # 0-100
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    created_at = db.Column(db.DateTime, default=utcnow)
    schedules = db.relationship("Schedule", backref="vehicle", lazy=True, cascade="all, delete-orphan")
    now_playing = db.Column(db.String(200), default="Nothing")
    now_playing_file_id = db.Column(db.Integer, nullable=True)
    driver_name = db.Column(db.String(100), default="")
    route_id = db.Column(db.Integer, default=0)
    latitude = db.Column(db.Float, nullable=True)
    longitude = db.Column(db.Float, nullable=True)
    device_token = db.Column(db.String(40), unique=True, default=lambda: secrets.token_urlsafe(9))
    last_seen = db.Column(db.DateTime, nullable=True)


class AudioFile(db.Model):
    __tablename__ = "audio_files"
    id = db.Column(db.Integer, primary_key=True)
    filename = db.Column(db.String(200), nullable=False)
    original_name = db.Column(db.String(200), nullable=False)
    file_size = db.Column(db.Integer, default=0)
    duration = db.Column(db.String(10), default="0:00")
    duration_seconds = db.Column(db.Float, default=0.0)
    category = db.Column(db.String(50), default="general")  # music / announcement / emergency / general
    ai_category = db.Column(db.String(50), nullable=True)
    ai_confidence = db.Column(db.Float, nullable=True)
    ai_tags = db.Column(db.Text, default="[]")
    play_count = db.Column(db.Integer, default=0)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    uploaded_at = db.Column(db.DateTime, default=utcnow)

    @property
    def tags(self):
        try:
            return json.loads(self.ai_tags or "[]")
        except ValueError:
            return []


class Schedule(db.Model):
    __tablename__ = "schedules"
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(150), nullable=False)
    audio_file_id = db.Column(db.Integer, db.ForeignKey("audio_files.id"), nullable=False)
    vehicle_id = db.Column(db.Integer, db.ForeignKey("vehicles.id"), nullable=False)
    start_time = db.Column(db.DateTime, nullable=False)
    end_time = db.Column(db.DateTime, nullable=False)
    repeat_days = db.Column(db.String(100), default="daily")
    is_active = db.Column(db.Boolean, default=True)
    last_run = db.Column(db.DateTime, nullable=True)
    run_count = db.Column(db.Integer, default=0)
    created_at = db.Column(db.DateTime, default=utcnow)
    audio_file = db.relationship("AudioFile", backref=db.backref("schedules", cascade="all, delete-orphan"))


class EmergencyAlert(db.Model):
    __tablename__ = "emergency_alerts"
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(150), nullable=False)
    message = db.Column(db.Text, nullable=False)
    target = db.Column(db.String(50), default="all")  # all / specific vehicle id
    vehicle_id = db.Column(db.Integer, db.ForeignKey("vehicles.id"), nullable=True)
    severity = db.Column(db.String(20), default="high")  # critical / high / medium
    source = db.Column(db.String(20), default="manual")  # manual / ai
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    delivered = db.Column(db.Integer, default=0)
    acknowledged = db.Column(db.Integer, default=0)
    is_active = db.Column(db.Boolean, default=True)
    resolved_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=utcnow)


class AcousticEvent(db.Model):
    """A road-sound detection produced by the ML engine."""
    __tablename__ = "acoustic_events"
    id = db.Column(db.Integer, primary_key=True)
    vehicle_id = db.Column(db.Integer, db.ForeignKey("vehicles.id"), nullable=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    label = db.Column(db.String(40), nullable=False)
    confidence = db.Column(db.Float, default=0.0)
    severity = db.Column(db.String(20), default="info")
    action_taken = db.Column(db.String(40), default="none")
    probabilities = db.Column(db.Text, default="{}")
    source = db.Column(db.String(20), default="upload")  # upload / mic / simulator / device
    latency_ms = db.Column(db.Float, default=0.0)
    latitude = db.Column(db.Float, nullable=True)
    longitude = db.Column(db.Float, nullable=True)
    created_at = db.Column(db.DateTime, default=utcnow)
    vehicle = db.relationship("Vehicle", backref=db.backref("acoustic_events", cascade="all, delete-orphan"))


class PlaybackEvent(db.Model):
    __tablename__ = "playback_events"
    id = db.Column(db.Integer, primary_key=True)
    vehicle_id = db.Column(db.Integer, db.ForeignKey("vehicles.id"), nullable=False)
    audio_file_id = db.Column(db.Integer, db.ForeignKey("audio_files.id"), nullable=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    track_name = db.Column(db.String(200), default="")
    category = db.Column(db.String(50), default="general")
    source = db.Column(db.String(20), default="manual")  # manual / schedule
    started_at = db.Column(db.DateTime, default=utcnow)
    vehicle = db.relationship("Vehicle", backref=db.backref("playbacks", cascade="all, delete-orphan"))


class ActivityLog(db.Model):
    __tablename__ = "activity_logs"
    id = db.Column(db.Integer, primary_key=True)
    action = db.Column(db.String(200), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    details = db.Column(db.Text, default="")
    kind = db.Column(db.String(20), default="info")  # info / playback / alert / ai / system
    timestamp = db.Column(db.DateTime, default=utcnow)
