import csv
import io
from datetime import date

from flask import Blueprint, render_template, request, redirect, url_for, flash, Response
from flask_login import current_user
from sqlalchemy import or_
from werkzeug.security import generate_password_hash, check_password_hash

from models import db, Exam, Course, Slot, Booking, Evaluation
from utils import role_required, parse_int, add_log, refresh_slot_status

student_bp = Blueprint("student", __name__, url_prefix="/student")


@student_bp.route("/")
@role_required("student")
def dashboard():
    open_exams = [e for e in Exam.query.all() if e.booking_open()]
    my_bookings = Booking.query.filter_by(student_id=current_user.id).filter(Booking.status != "Cancelled").all()
    available_slots = sum(
        Slot.query.filter_by(exam_id=e.id, status="Available").count() for e in open_exams
    )
    published_results = [b for b in my_bookings if b.exam.results_published and b.evaluation]

    upcoming = [b for b in my_bookings if b.status == "Booked"]
    upcoming.sort(key=lambda b: (b.slot.date, b.slot.start_time))

    return render_template(
        "student/dashboard.html", open_exams=open_exams, available_slots=available_slots,
        booked_count=len(my_bookings), published_results=published_results, upcoming=upcoming[:5],
        latest_results=published_results[:5],
    )


@student_bp.route("/exams")
@role_required("student")
def exams():
    q = request.args.get("q", "").strip()
    exam_type = request.args.get("exam_type", "")
    course_id = parse_int(request.args.get("course_id"))
    open_only = request.args.get("open_only") == "1"

    query = Exam.query.join(Course).filter(Exam.status != "Draft")
    if q:
        query = query.filter(or_(Exam.name.ilike(f"%{q}%"), Course.name.ilike(f"%{q}%")))
    if exam_type:
        query = query.filter(Exam.exam_type == exam_type)
    if course_id:
        query = query.filter(Exam.course_id == course_id)

    exam_list = query.order_by(Exam.created_at.desc()).all()
    if open_only:
        exam_list = [e for e in exam_list if e.booking_open()]

    courses_list = Course.query.order_by(Course.name).all()
    return render_template(
        "student/exams.html", exams=exam_list, courses=courses_list,
        q=q, exam_type=exam_type, course_id=course_id, open_only=open_only,
    )


# R9: one non-cancelled booking per student per exam
def my_active_booking(exam_id):
    return Booking.query.filter(
        Booking.student_id == current_user.id, Booking.exam_id == exam_id, Booking.status != "Cancelled"
    ).first()


@student_bp.route("/exams/<int:exam_id>")
@role_required("student")
def exam_detail(exam_id):
    exam = db.get_or_404(Exam, exam_id)
    slots = [s for s in exam.slots if s.status != "Cancelled"]
    existing_booking = my_active_booking(exam.id)
    return render_template("student/exam_detail.html", exam=exam, slots=slots, existing_booking=existing_booking)


# R6/R7/R8/R9: book only while open, only one active booking per exam,
# only into a slot with seats, then close the slot out if it just filled up
@student_bp.route("/slots/<int:slot_id>/book", methods=["POST"])
@role_required("student")
def book(slot_id):
    slot = db.get_or_404(Slot, slot_id)
    exam = slot.exam

    if not exam.booking_open():
        flash("Booking is not open for this exam.", "danger")
        return redirect(url_for("student.exam_detail", exam_id=exam.id))
    if my_active_booking(exam.id):
        flash("You already have a booking for this exam.", "danger")
        return redirect(url_for("student.exam_detail", exam_id=exam.id))
    if slot.status != "Available" or slot.available_seats <= 0:
        flash("This slot is no longer available.", "danger")
        return redirect(url_for("student.exam_detail", exam_id=exam.id))

    booking = Booking(student_id=current_user.id, slot_id=slot.id, exam_id=exam.id, status="Booked")
    db.session.add(booking)
    db.session.flush()

    slot.available_seats -= 1
    refresh_slot_status(slot)
    add_log(booking.id, "Booked", f"Slot #{slot.id} on {slot.date}", done_by=current_user)
    db.session.commit()
    flash("Slot booked successfully.", "success")
    return redirect(url_for("student.bookings"))


# R10: a student may cancel only their own Booked, unevaluated booking, before booking_end
@student_bp.route("/bookings/<int:booking_id>/cancel", methods=["POST"])
@role_required("student")
def cancel(booking_id):
    booking = db.get_or_404(Booking, booking_id)
    if booking.student_id != current_user.id:
        flash("That is not your booking.", "danger")
        return redirect(url_for("student.bookings"))
    if booking.status != "Booked":
        flash("Only a booked, unevaluated booking can be cancelled.", "danger")
        return redirect(url_for("student.bookings"))
    if date.today() > booking.exam.booking_end:
        flash("The booking window for this exam has closed.", "danger")
        return redirect(url_for("student.bookings"))

    booking.status = "Cancelled"
    booking.cancelled_at = date.today()
    booking.slot.available_seats += 1
    refresh_slot_status(booking.slot)
    add_log(booking.id, "Cancelled", "Cancelled by student", done_by=current_user)
    db.session.commit()
    flash("Booking cancelled.", "success")
    return redirect(url_for("student.bookings"))


@student_bp.route("/bookings")
@role_required("student")
def bookings():
    all_bookings = Booking.query.filter_by(student_id=current_user.id).order_by(Booking.booked_at.desc()).all()
    upcoming = [b for b in all_bookings if b.status == "Booked"]
    return render_template("student/bookings.html", upcoming=upcoming, history=all_bookings)


# ---------- results ----------

# R13: marks are visible only once the exam's results are published
def published_results():
    return [
        b for b in Booking.query.filter_by(student_id=current_user.id).all()
        if b.exam.results_published and b.evaluation
    ]


@student_bp.route("/results")
@role_required("student")
def results():
    return render_template("student/results.html", results=published_results())


@student_bp.route("/results/<int:booking_id>/scorecard")
@role_required("student")
def scorecard(booking_id):
    booking = db.get_or_404(Booking, booking_id)
    if booking.student_id != current_user.id or not booking.exam.results_published or not booking.evaluation:
        flash("Scorecard is not available.", "danger")
        return redirect(url_for("student.results"))

    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["Exam", booking.exam.name])
    writer.writerow(["Criterion", "Marks", "Max Marks"])
    for score in booking.evaluation.scores:
        writer.writerow([score.rubric.criterion, score.marks, score.rubric.max_marks])
    writer.writerow(["Total", booking.evaluation.total_marks, booking.exam.max_marks])
    writer.writerow(["Remarks", booking.evaluation.remarks or ""])

    return Response(
        buffer.getvalue(), mimetype="text/csv",
        headers={"Content-Disposition": f"attachment; filename=scorecard_{booking.id}.csv"},
    )


# ---------- profile ----------

@student_bp.route("/profile", methods=["GET", "POST"])
@role_required("student")
def profile():
    if request.method == "POST":
        current_user.name = request.form.get("name", "").strip()
        current_user.phone = request.form.get("phone", "").strip()
        current_user.department = request.form.get("department", "").strip()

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
        return redirect(url_for("student.profile"))

    return render_template("student/profile.html")
