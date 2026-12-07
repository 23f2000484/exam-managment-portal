from flask import Blueprint, jsonify
from flask_login import current_user

from models import Course, Exam, Slot, User, Booking

api_bp = Blueprint("api", __name__, url_prefix="/api")


def require_login():
    if not current_user.is_authenticated:
        return jsonify({"error": "Login required"}), 401
    return None


def require_admin():
    unauthorized = require_login()
    if unauthorized:
        return unauthorized
    if current_user.role != "admin":
        return jsonify({"error": "Admins only"}), 403
    return None


def course_json(c):
    return {"id": c.id, "code": c.code, "name": c.name, "credits": c.credits, "status": c.status}


def exam_json(e, detailed=False):
    data = {
        "id": e.id, "name": e.name, "exam_type": e.exam_type, "course_id": e.course_id,
        "status": e.status, "results_published": e.results_published,
    }
    if detailed:
        data["rubrics"] = [{"id": r.id, "criterion": r.criterion, "max_marks": r.max_marks} for r in e.rubrics]
        data["slots"] = [slot_json(s) for s in e.slots]
        data["examiners"] = [{"id": x.id, "name": x.name} for x in e.examiners]
    return data


def slot_json(s):
    return {
        "id": s.id, "exam_id": s.exam_id, "examiner_id": s.examiner_id,
        "date": str(s.date), "start_time": str(s.start_time), "end_time": str(s.end_time),
        "venue": s.venue, "capacity": s.capacity, "available_seats": s.available_seats, "status": s.status,
    }


def booking_json(b):
    return {
        "id": b.id, "student_id": b.student_id, "slot_id": b.slot_id, "exam_id": b.exam_id, "status": b.status,
    }


@api_bp.route("/courses")
def courses():
    unauthorized = require_login()
    if unauthorized:
        return unauthorized
    return jsonify([course_json(c) for c in Course.query.all()])


@api_bp.route("/courses/<int:course_id>")
def course_detail(course_id):
    unauthorized = require_login()
    if unauthorized:
        return unauthorized
    course = Course.query.get_or_404(course_id)
    return jsonify(course_json(course))


@api_bp.route("/exams")
def exams():
    from flask import request
    unauthorized = require_login()
    if unauthorized:
        return unauthorized
    status = request.args.get("status")
    query = Exam.query
    if status:
        query = query.filter_by(status=status)
    return jsonify([exam_json(e) for e in query.all()])


@api_bp.route("/exams/<int:exam_id>")
def exam_detail(exam_id):
    unauthorized = require_login()
    if unauthorized:
        return unauthorized
    exam = Exam.query.get_or_404(exam_id)
    return jsonify(exam_json(exam, detailed=True))


@api_bp.route("/exams/<int:exam_id>/slots")
def exam_slots(exam_id):
    unauthorized = require_login()
    if unauthorized:
        return unauthorized
    exam = Exam.query.get_or_404(exam_id)
    return jsonify([slot_json(s) for s in exam.slots])


@api_bp.route("/examiners")
def examiners():
    unauthorized = require_admin()
    if unauthorized:
        return unauthorized
    return jsonify([
        {"id": u.id, "name": u.name, "email": u.email, "status": u.status}
        for u in User.query.filter_by(role="examiner").all()
    ])


@api_bp.route("/students")
def students():
    unauthorized = require_admin()
    if unauthorized:
        return unauthorized
    return jsonify([
        {"id": u.id, "name": u.name, "email": u.email, "roll_no": u.roll_no}
        for u in User.query.filter_by(role="student").all()
    ])


@api_bp.route("/bookings")
def bookings():
    unauthorized = require_login()
    if unauthorized:
        return unauthorized

    if current_user.role == "admin":
        query = Booking.query.all()
    elif current_user.role == "student":
        query = Booking.query.filter_by(student_id=current_user.id).all()
    else:  # examiner: only bookings in their own slots
        slot_ids = [s.id for s in current_user.slots]
        query = Booking.query.filter(Booking.slot_id.in_(slot_ids)).all() if slot_ids else []

    return jsonify([booking_json(b) for b in query])
