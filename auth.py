from datetime import datetime, timezone
from flask import Blueprint, render_template, redirect, url_for, flash, request
from flask_login import login_user, logout_user, login_required, current_user
from models import db, User, Vehicle, AcousticEvent, PlaybackEvent
from services import log_activity

auth_bp = Blueprint("auth", __name__)


@auth_bp.route("/")
def index():
    from ml.inference import load_metrics
    metrics = load_metrics()
    best = None
    if metrics:
        best = next((r for r in metrics["leaderboard"] if r["name"] == metrics["best_model"]), None)
    stats = {
        "vehicles": Vehicle.query.count(),
        "plays": PlaybackEvent.query.count(),
        "detections": AcousticEvent.query.count(),
    }
    return render_template("landing.html", metrics=metrics, best=best, stats=stats)


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("fleet.dashboard"))
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        user = User.query.filter_by(username=username).first()
        if user and user.check_password(password):
            if user.is_active_user is False:
                flash("This account has been disabled by an administrator.", "danger")
                return render_template("login.html")
            login_user(user, remember=True)
            user.last_login = datetime.now(timezone.utc)
            log_activity(user.id, "Logged in", kind="system")
            flash(f"Welcome back, {user.username}.", "success")
            nxt = request.args.get("next")
            return redirect(nxt if nxt and nxt.startswith("/") else url_for("fleet.dashboard"))
        flash("Invalid username or password.", "danger")
    return render_template("login.html")


@auth_bp.route("/register", methods=["GET", "POST"])
def register():
    if current_user.is_authenticated:
        return redirect(url_for("fleet.dashboard"))
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        email = request.form.get("email", "").strip()
        password = request.form.get("password", "")
        confirm = request.form.get("confirm_password", "")

        if not username or not email or not password:
            flash("All fields are required.", "danger")
        elif password != confirm:
            flash("Passwords do not match.", "danger")
        elif len(password) < 6:
            flash("Password must be at least 6 characters.", "danger")
        elif User.query.filter_by(username=username).first():
            flash("Username already taken.", "danger")
        elif User.query.filter_by(email=email).first():
            flash("Email already registered.", "danger")
        else:
            user = User(username=username, email=email, role="operator")
            user.set_password(password)
            db.session.add(user)
            db.session.commit()
            flash("Account created. Please log in.", "success")
            return redirect(url_for("auth.login"))
    return render_template("register.html")


@auth_bp.route("/logout")
@login_required
def logout():
    logout_user()
    flash("Logged out.", "info")
    return redirect(url_for("auth.index"))
