import os
import random

# LightGBM has to load its OpenMP runtime before scikit-learn does (Windows segfault otherwise).
try:
    import lightgbm  # noqa: F401
except ImportError:
    pass

from datetime import timezone
from flask import Flask
from flask_login import LoginManager
from sqlalchemy import inspect, text

from config import Config
from extensions import socketio
from models import db, User, Vehicle

login_manager = LoginManager()


def create_app():
    app = Flask(__name__)
    app.config.from_object(Config)

    os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)
    os.makedirs(app.config["DETECTION_FOLDER"], exist_ok=True)

    db.init_app(app)
    login_manager.init_app(app)
    login_manager.login_view = "auth.login"
    login_manager.login_message_category = "warning"
    socketio.init_app(app)

    @login_manager.user_loader
    def load_user(user_id):
        return db.session.get(User, int(user_id))

    from auth import auth_bp
    from vehicles import vehicles_bp
    from audio import audio_bp
    from fleet import fleet_bp
    from ai import ai_bp
    from analytics import analytics_bp
    from admin import admin_bp
    from device import device_bp
    import realtime  # noqa: F401  (registers socket handlers)

    for bp in (auth_bp, vehicles_bp, audio_bp, fleet_bp, ai_bp, analytics_bp, admin_bp, device_bp):
        app.register_blueprint(bp)

    @app.template_filter("localtime")
    def localtime(dt, fmt="%d %b %H:%M"):
        if dt is None:
            return "-"
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone().strftime(fmt)

    @app.context_processor
    def inject_globals():
        return {"APP_NAME": app.config["APP_NAME"]}

    @app.template_filter("isoutc")
    def isoutc(dt):
        if dt is None:
            return ""
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.isoformat()

    with app.app_context():
        db.create_all()
        _auto_migrate()
        _seed()

    return app


def _auto_migrate():
    """Add columns introduced by newer model versions to an existing SQLite DB (keeps user data)."""
    insp = inspect(db.engine)
    with db.engine.begin() as conn:
        for table in db.metadata.sorted_tables:
            if not insp.has_table(table.name):
                continue
            existing = {c["name"] for c in insp.get_columns(table.name)}
            for col in table.columns:
                if col.name in existing:
                    continue
                ddl = col.type.compile(dialect=db.engine.dialect)
                default = ""
                if col.default is not None and col.default.is_scalar:
                    val = col.default.arg
                    default = f" DEFAULT {int(val) if isinstance(val, bool) else repr(val)}"
                conn.execute(text(f'ALTER TABLE {table.name} ADD COLUMN "{col.name}" {ddl}{default}'))
    # back-fill device tokens for vehicles created before the column existed
    import secrets
    for v in Vehicle.query.filter((Vehicle.device_token.is_(None)) | (Vehicle.device_token == "")).all():
        v.device_token = secrets.token_urlsafe(9)
    db.session.commit()


DEMO_FLEET = [
    ("City Express 01", "TS09UB4521", "bus", "R. Kumar", 0),
    ("Metro Shuttle 07", "TS10UC1187", "bus", "S. Reddy", 2),
    ("Airport Cab 12", "TS07TA3390", "car", "A. Khan", 5),
    ("Heritage Tour 03", "TS11UD7702", "bus", "P. Naidu", 3),
    ("Logistics Truck 21", "TS08UE9914", "truck", "M. Rao", 4),
    ("Exec Sedan 05", "TS09EX0505", "car", "V. Sharma", 1),
]


def _seed():
    admin = User.query.filter_by(role="admin").first()
    if not admin:
        admin = User(username="admin", email="admin@vehicleaudio.com", role="admin")
        admin.set_password("admin123")
        db.session.add(admin)
        db.session.commit()
    if Vehicle.query.filter_by(user_id=admin.id).count() < 3:  # give the demo admin a fleet to watch
        for name, reg, vtype, driver, route in DEMO_FLEET:
            if Vehicle.query.filter_by(registration_no=reg).first():
                continue
            db.session.add(Vehicle(name=name, registration_no=reg, vehicle_type=vtype, driver_name=driver,
                                   route_id=route, user_id=admin.id, volume=random.choice([35, 45, 55, 60]),
                                   status="maintenance" if reg == "TS08UE9914" else "online"))
        db.session.commit()


app = create_app()

if __name__ == "__main__":
    from realtime import start_workers
    from ml.inference import engine

    import threading
    from audio import backfill_tags

    start_workers(app)

    def warm_up():  # load TensorFlow/YAMNet in the background, then tag any untagged uploads
        engine.load()
        backfill_tags(app)
    threading.Thread(target=warm_up, daemon=True).start()
    print(f"\n  {app.config['APP_NAME']} running on  http://127.0.0.1:5000\n")
    socketio.run(app, host="127.0.0.1", port=5000, debug=True, use_reloader=False, allow_unsafe_werkzeug=True)
