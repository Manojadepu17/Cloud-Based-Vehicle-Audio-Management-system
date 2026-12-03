import secrets
from flask import Blueprint, render_template, redirect, url_for, flash, request, jsonify, abort
from flask_login import login_required, current_user
from models import db, Vehicle, AudioFile
from realtime import ROUTES, telemetry_for
import services as S

vehicles_bp = Blueprint("vehicles", __name__)


def _own_vehicle(vehicle_id):
    v = Vehicle.query.get_or_404(vehicle_id)
    if v.user_id != current_user.id:
        abort(403)
    return v


@vehicles_bp.route("/vehicles")
@login_required
def list_vehicles():
    vehicles = Vehicle.query.filter_by(user_id=current_user.id).order_by(Vehicle.created_at.desc()).all()
    files = AudioFile.query.filter_by(user_id=current_user.id).order_by(AudioFile.original_name).all()
    telem = {v.id: telemetry_for(v.id) for v in vehicles}
    return render_template("vehicles.html", vehicles=vehicles, files=files, telem=telem, routes=ROUTES,
                           device_online=S.device_online)


@vehicles_bp.route("/vehicles/add", methods=["GET", "POST"])
@login_required
@S.role_required("admin", "operator")
def add_vehicle():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        reg_no = request.form.get("registration_no", "").strip().upper()
        vtype = request.form.get("vehicle_type", "car")
        driver = request.form.get("driver_name", "").strip()
        route_id = int(request.form.get("route_id", 0) or 0)

        if not name or not reg_no:
            flash("Name and registration number are required.", "danger")
        elif Vehicle.query.filter_by(registration_no=reg_no).first():
            flash("Registration number already exists.", "danger")
        else:
            vehicle = Vehicle(name=name, registration_no=reg_no, vehicle_type=vtype, driver_name=driver,
                              route_id=route_id % len(ROUTES), user_id=current_user.id)
            db.session.add(vehicle)
            db.session.commit()
            S.log_activity(current_user.id, f"Added vehicle: {name} ({reg_no})", kind="system")
            flash(f"Vehicle '{name}' provisioned. Open its head unit to connect the device.", "success")
            return redirect(url_for("vehicles.list_vehicles"))
    return render_template("add_vehicle.html", routes=ROUTES)


@vehicles_bp.route("/vehicles/<int:vehicle_id>/delete", methods=["POST"])
@login_required
@S.role_required("admin", "operator")
def delete_vehicle(vehicle_id):
    vehicle = _own_vehicle(vehicle_id)
    name = vehicle.name
    db.session.delete(vehicle)
    db.session.commit()
    S.log_activity(current_user.id, f"Deleted vehicle: {name}", kind="system")
    flash(f"Vehicle '{name}' deleted.", "warning")
    return redirect(url_for("vehicles.list_vehicles"))


@vehicles_bp.route("/vehicles/<int:vehicle_id>/rotate-token", methods=["POST"])
@login_required
@S.role_required("admin", "operator")
def rotate_token(vehicle_id):
    vehicle = _own_vehicle(vehicle_id)
    vehicle.device_token = secrets.token_urlsafe(9)
    db.session.commit()
    S.log_activity(current_user.id, f"Rotated device key for {vehicle.name}", kind="system")
    flash(f"New device key issued for {vehicle.name}. Old head-unit sessions are revoked.", "info")
    return redirect(url_for("vehicles.list_vehicles"))


@vehicles_bp.route("/vehicles/<int:vehicle_id>/volume", methods=["POST"])
@login_required
@S.role_required("admin", "operator")
def set_volume(vehicle_id):
    vehicle = _own_vehicle(vehicle_id)
    S.set_volume(vehicle, (request.get_json(silent=True) or {}).get("volume", 50))
    return jsonify({"status": "ok", "volume": vehicle.volume})


@vehicles_bp.route("/vehicles/<int:vehicle_id>/status", methods=["POST"])
@login_required
@S.role_required("admin", "operator")
def set_status(vehicle_id):
    vehicle = _own_vehicle(vehicle_id)
    wanted = (request.get_json(silent=True) or {}).get("status")
    order = ["online", "offline", "maintenance"]
    vehicle.status = wanted if wanted in order else order[(order.index(vehicle.status) + 1) % 3 if vehicle.status in order else 0]
    db.session.commit()
    S.emit_vehicle(vehicle.id, "command", {"type": "status", "status": vehicle.status})
    S.emit_user(current_user.id, "vehicle_update", S.vehicle_payload(vehicle))
    S.log_activity(current_user.id, f"{vehicle.name} set to {vehicle.status}", kind="system")
    return jsonify({"status": "ok", "vehicle_status": vehicle.status})
