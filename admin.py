from flask import Blueprint, render_template, redirect, url_for, flash, request
from flask_login import login_required, current_user

from models import db, User, Vehicle, AudioFile, ActivityLog
import services as S

admin_bp = Blueprint("admin", __name__, url_prefix="/admin")
ROLES = ["admin", "operator", "viewer"]


@admin_bp.route("/users")
@login_required
@S.role_required("admin")
def users():
    rows = []
    for u in User.query.order_by(User.created_at).all():
        rows.append({"user": u, "vehicles": Vehicle.query.filter_by(user_id=u.id).count(),
                     "files": AudioFile.query.filter_by(user_id=u.id).count()})
    audit = ActivityLog.query.order_by(ActivityLog.timestamp.desc()).limit(40).all()
    names = {u.id: u.username for u in User.query.all()}
    return render_template("admin_users.html", rows=rows, roles=ROLES, audit=audit, names=names)


@admin_bp.route("/users/<int:user_id>", methods=["POST"])
@login_required
@S.role_required("admin")
def update_user(user_id):
    u = User.query.get_or_404(user_id)
    role = request.form.get("role")
    active = request.form.get("active")
    if u.id == current_user.id and (role not in (None, "admin") or active == "0"):
        flash("You cannot demote or disable your own admin account.", "danger")
        return redirect(url_for("admin.users"))
    if role in ROLES:
        u.role = role
    if active in ("0", "1"):
        u.is_active_user = active == "1"
    db.session.commit()
    S.log_activity(current_user.id, f"Updated user {u.username}: role={u.role}, active={u.is_active_user}", kind="system")
    flash(f"{u.username} updated.", "success")
    return redirect(url_for("admin.users"))
