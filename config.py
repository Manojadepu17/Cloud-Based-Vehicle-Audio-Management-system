import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


class Config:
    APP_NAME = "SonicFleet"  # product name shown in the UI
    SECRET_KEY = os.environ.get("SECRET_KEY", "vehicle-audio-mgmt-secret-key-2027")
    SQLALCHEMY_DATABASE_URI = "sqlite:///vehicle_audio.db"
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = {"connect_args": {"check_same_thread": False, "timeout": 15}}
    UPLOAD_FOLDER = os.path.join(BASE_DIR, "uploads")
    DETECTION_FOLDER = os.path.join(BASE_DIR, "uploads", "detections")
    MAX_CONTENT_LENGTH = 50 * 1024 * 1024  # 50 MB max upload
    ALLOWED_AUDIO_EXTENSIONS = {"mp3", "wav", "ogg", "flac", "aac", "m4a", "webm"}

    # Real-time engine
    TELEMETRY_INTERVAL = 2.0          # seconds between GPS / sensor pushes
    SCHEDULER_INTERVAL = 10.0         # seconds between schedule checks
    DEMO_EVENT_INTERVAL = 40.0        # seconds between simulated road events (when autopilot is on)
    DUCK_SECONDS = 12                 # how long audio is ducked after a siren
    MAP_CENTER = (17.3850, 78.4867)   # Hyderabad
