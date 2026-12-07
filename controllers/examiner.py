from datetime import date

from flask import Blueprint, render_template, request, redirect, url_for, flash
from flask_login import login_required, current_user
from werkzeug.security import generate_password_hash, check_password_hash

from models import db, Exam, Slot, Booking, Evaluation, EvaluationScore, Rubric
from utils import role_required, parse_date, parse_time, parse_int, parse_float, add_log, has_clash

examiner_bp = Blueprint("examiner", __name__, url_prefix="/examiner")


@examiner_bp.route("/")
@role_required("examiner")
def dashboard():
    assigned_exams = current_user.assigned_exams
    my_slots = current_user.slots
    slot_ids = [s.id for s in my_slots]
    students_booked = Booking.query.filter(Booking.slot_id.in_(slot_ids), Booking.status != "Cancelled").count() if slot_ids else 0
    pending_evals = Booking.query.filter(
        Booking.slot_id.in_(slot_ids), Booking.status == "Booked"
    ).all() if slot_ids else []
    upcoming_slots = [s for s in my_slots if s.date >= date.today() and s.status != "Cancelled"]
    upcoming_slots.sort(key=lambda s: (s.date, s.start_time))

    return render_template(
        "examiner/dashboard.html", assigned_exams=assigned_exams, slot_count=len(my_slots),
        students_booked=students_booked, pending_evals=pending_evals, upcoming_slots=upcoming_slots,
    )


@examiner_bp.route("/exams")
@role_required("examiner")
def exams():
    return render_template("examiner/exams.html", exams=current_user.assigned_exams)


# R4: date not in the past and not before booking opens; end after start; length
# at least the exam's duration; capacity 1-100; no clash with the examiner's own slots
def read_slot_form(exam, form, exclude_slot_id=None):
    errors = []
    slot_date = parse_date(form.get("date"))
    start_time = parse_time(form.get("start_time"))
    end_time = parse_time(form.get("end_time"))
    venue = form.get("venue", "").strip()
    capacity = parse_int(form.get("capacity"))

    if not slot_date or not start_time or not end_time:
        errors.append("Date, start time and end time are required.")
        return None, errors

    if slot_date < date.today() or slot_date < exam.booking_start:
        errors.append("Slot date cannot be before today or before the exam's booking start date.")
    if end_time <= start_time:
        errors.append("End time must be after start time.")
    else:
        minutes = (end_time.hour * 60 + end_time.minute) - (start_time.hour * 60 + start_time.minute)
        if minutes < exam.duration:
            errors.append(f"Slot must be at least {exam.duration} minutes long.")
    if not capacity or capacity < 1 or capacity > 100:
        errors.append("Capacity must be between 1 and 100.")
    if start_time and end_time and has_clash(current_user.id, slot_date, start_time, end_time, exclude_slot_id):
        errors.append("This clashes with one of your other slots.")

    return {
        "date": slot_date, "start_time": start_time, "end_time": end_time,
        "venue": venue, "capacity": capacity,
    }, errors


# R3: an examiner may only create slots for an exam they're assigned to, while the window is open
@examiner_bp.route("/exams/<int:exam_id>/slots/new", methods=["GET", "POST"])
@role_required("examiner")
def slot_new(exam_id):
    exam = db.get_or_404(Exam, exam_id)
    if exam not in current_user.assigned_exams:
        flash("You are not assigned to this exam.", "danger")
        return redirect(url_for("examiner.exams"))
    if not exam.slot_creation_open():
        flash("Slot creation is not open for this exam.", "danger")
        return redirect(url_for("examiner.exams"))

    if request.method == "POST":
        data, errors = read_slot_form(exam, request.form)
        if errors:
            for e in errors:
                flash(e, "danger")
            return redirect(request.url)

        slot = Slot(
            exam_id=exam.id, examiner_id=current_user.id, status="Available",
            available_seats=data["capacity"], **data,
        )
        db.session.add(slot)
        db.session.commit()
        flash("Slot created.", "success")
        return redirect(url_for("examiner.slots"))

    return render_template("examiner/slot_form.html", exam=exam, slot=None)


# R5: an examiner may edit/remove their own slot only before booking starts and with no active bookings
def can_modify(slot):
    return (
        slot.examiner_id == current_user.id
        and not slot.exam.booking_started()
        and len(slot.active_bookings()) == 0
    )


@examiner_bp.route("/slots")
@role_required("examiner")
def slots():
    return render_template("examiner/slots.html", slots=current_user.slots)


@examiner_bp.route("/slots/<int:slot_id>")
@role_required("examiner")
def slot_detail(slot_id):
    slot = db.get_or_404(Slot, slot_id)
    if slot.examiner_id != current_user.id:
        flash("That is not your slot.", "danger")
        return redirect(url_for("examiner.slots"))
    return render_template("examiner/slot_detail.html", slot=slot)


@examiner_bp.route("/slots/<int:slot_id>/edit", methods=["GET", "POST"])
@role_required("examiner")
def slot_edit(slot_id):
    slot = db.get_or_404(Slot, slot_id)
    if not can_modify(slot):
        flash("This slot can no longer be edited.", "danger")
        return redirect(url_for("examiner.slots"))

    if request.method == "POST":
        data, errors = read_slot_form(slot.exam, request.form, exclude_slot_id=slot.id)
        if errors:
            for e in errors:
                flash(e, "danger")
            return redirect(request.url)
        for key, value in data.items():
            setattr(slot, key, value)
        slot.available_seats = data["capacity"]
        slot.status = "Available"
        db.session.commit()
        flash("Slot updated.", "success")
        return redirect(url_for("examiner.slots"))

    return render_template("examiner/slot_form.html", exam=slot.exam, slot=slot)


@examiner_bp.route("/slots/<int:slot_id>/delete", methods=["POST"])
@role_required("examiner")
def slot_delete(slot_id):
    slot = db.get_or_404(Slot, slot_id)
    if not can_modify(slot):
        flash("This slot can no longer be removed.", "danger")
    else:
        db.session.delete(slot)
        db.session.commit()
        flash("Slot removed.", "success")
    return redirect(url_for("examiner.slots"))


# ---------- evaluation ----------

# R11/R12: only the slot's own examiner may evaluate, only before results are published,
# only once the exam has rubrics; each criterion's marks must stay within its max
@examiner_bp.route("/evaluate/<int:booking_id>", methods=["GET", "POST"])
@role_required("examiner")
def evaluate(booking_id):
    booking = db.get_or_404(Booking, booking_id)
    exam = booking.exam

    if booking.slot.examiner_id != current_user.id:
        flash("You can only evaluate your own students.", "danger")
        return redirect(url_for("examiner.dashboard"))
    if booking.status == "Cancelled":
        flash("This booking was cancelled.", "danger")
        return redirect(url_for("examiner.dashboard"))
    if not exam.rubrics:
        flash("This exam has no rubrics yet; ask the admin to add them.", "danger")
        return redirect(url_for("examiner.dashboard"))
    if exam.results_published:
        flash("Results are published; marks are locked.", "danger")
        return redirect(url_for("examiner.dashboard"))

    if request.method == "POST":
        remarks = request.form.get("remarks", "").strip()
        scores = {}
        errors = []
        for rubric in exam.rubrics:
            marks = parse_float(request.form.get(f"score_{rubric.id}"))
            if marks is None or marks < 0 or marks > rubric.max_marks:
                errors.append(f"{rubric.criterion}: marks must be between 0 and {rubric.max_marks}.")
            scores[rubric.id] = marks

        if errors:
            for e in errors:
                flash(e, "danger")
            return render_template("examiner/evaluate.html", booking=booking, exam=exam, rubrics=exam.rubrics, posted=request.form)

        evaluation = booking.evaluation
        if evaluation:
            evaluation.scores.clear()
        else:
            evaluation = Evaluation(booking_id=booking.id, examiner_id=current_user.id)
            db.session.add(evaluation)

        for rubric in exam.rubrics:
            evaluation.scores.append(EvaluationScore(rubric_id=rubric.id, marks=scores[rubric.id]))

        evaluation.total_marks = sum(scores.values())
        evaluation.remarks = remarks
        booking.status = "Completed"
        add_log(booking.id, "Evaluated", f"Total marks: {evaluation.total_marks}", done_by=current_user)
        db.session.commit()
        flash("Evaluation saved.", "success")
        return redirect(url_for("examiner.dashboard"))

    return render_template("examiner/evaluate.html", booking=booking, exam=exam, rubrics=exam.rubrics, posted=None)


# ---------- profile ----------

@examiner_bp.route("/profile", methods=["GET", "POST"])
@role_required("examiner")
def profile():
    if request.method == "POST":
        current_user.name = request.form.get("name", "").strip()
        current_user.phone = request.form.get("phone", "").strip()
        current_user.department = request.form.get("department", "").strip()
        current_user.designation = request.form.get("designation", "").strip()

        new_password = request.form.get("new_password", "")
        if new_password:
            current_password = request.form.get("current_password", "")
            if not check_password_hash(current_user.password_hash, current_password):
                flash("Current password is incorrect.", "danger")
                return redirect(request.url)
            if len(new_password) < 6:
                flash("New password must be at least 6 characters.", "danger")
                return redirect(request.url)
            current_user.password_hash = generate_password_hash(new_password)

        db.session.commit()
        flash("Profile updated.", "success")
        return redirect(url_for("examiner.profile"))

    return render_template("examiner/profile.html")
