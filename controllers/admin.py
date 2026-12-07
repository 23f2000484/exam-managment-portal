import csv
import io
from datetime import date

from flask import Blueprint, render_template, request, redirect, url_for, flash, Response
from flask_login import login_required, current_user
from sqlalchemy import or_
from werkzeug.security import generate_password_hash

from models import (
    db, User, Course, Exam, Rubric, Slot, Booking, Evaluation, EvaluationScore, BookingLog
)
from utils import role_required, parse_date, parse_int, parse_float, add_log, has_clash, refresh_slot_status

admin_bp = Blueprint("admin", __name__, url_prefix="/admin")


# ---------- dashboard ----------

# Overview counts, pending-examiner approvals, exam progress bars and examiner workload
@admin_bp.route("/")
@role_required("admin")
def dashboard():
    counts = {
        "courses": Course.query.count(),
        "exams": Exam.query.count(),
        "examiners": User.query.filter_by(role="examiner").count(),
        "students": User.query.filter_by(role="student").count(),
        "slots": Slot.query.count(),
        "bookings": Booking.query.filter(Booking.status != "Cancelled").count(),
    }
    pending_examiners = User.query.filter_by(role="examiner", status="Pending").all()

    exams = Exam.query.order_by(Exam.created_at.desc()).all()
    exam_stats = []
    for exam in exams:
        capacity = sum(s.capacity for s in exam.slots if s.status != "Cancelled")
        booked = Booking.query.filter(Booking.exam_id == exam.id, Booking.status != "Cancelled").count()
        evaluated = Booking.query.filter(Booking.exam_id == exam.id, Booking.status == "Completed").count()
        exam_stats.append({"exam": exam, "capacity": capacity, "booked": booked, "evaluated": evaluated})

    examiners = User.query.filter_by(role="examiner", status="Active").all()
    workload = []
    for ex in examiners:
        slot_count = len(ex.slots)
        student_count = Booking.query.join(Slot).filter(Slot.examiner_id == ex.id, Booking.status != "Cancelled").count()
        evaluated_count = Booking.query.join(Slot).filter(Slot.examiner_id == ex.id, Booking.status == "Completed").count()
        workload.append({"examiner": ex, "slots": slot_count, "students": student_count, "evaluated": evaluated_count})

    return render_template(
        "admin/dashboard.html", counts=counts, pending_examiners=pending_examiners,
        exam_stats=exam_stats, workload=workload,
    )


# ---------- courses ----------

@admin_bp.route("/courses")
@role_required("admin")
def courses():
    q = request.args.get("q", "").strip()
    query = Course.query
    if q:
        query = query.filter(or_(Course.code.ilike(f"%{q}%"), Course.name.ilike(f"%{q}%")))
    course_list = query.order_by(Course.code).all()
    return render_template("admin/courses.html", courses=course_list, q=q)


# One route handles both creating (no id) and editing (id given) a course
@admin_bp.route("/courses/new", methods=["GET", "POST"])
@admin_bp.route("/courses/<int:course_id>/edit", methods=["GET", "POST"])
@role_required("admin")
def course_form(course_id=None):
    course = db.get_or_404(Course, course_id) if course_id else None

    if request.method == "POST":
        code = request.form.get("code", "").strip().upper()
        name = request.form.get("name", "").strip()
        description = request.form.get("description", "").strip()
        credits = parse_int(request.form.get("credits"), 4)
        status = request.form.get("status", "Active")

        if not code or not name:
            flash("Course code and name are required.", "danger")
            return redirect(request.url)

        existing = Course.query.filter_by(code=code).first()
        if existing and (not course or existing.id != course.id):
            flash("That course code is already used.", "danger")
            return redirect(request.url)

        if course is None:
            course = Course(code=code, name=name, description=description, credits=credits, status=status)
            db.session.add(course)
            flash("Course created.", "success")
        else:
            course.code, course.name = code, name
            course.description, course.credits, course.status = description, credits, status
            flash("Course updated.", "success")

        db.session.commit()
        return redirect(url_for("admin.courses"))

    return render_template("admin/course_form.html", course=course)


# R16: a course with exams cannot be removed
@admin_bp.route("/courses/<int:course_id>/delete", methods=["POST"])
@role_required("admin")
def course_delete(course_id):
    course = db.get_or_404(Course, course_id)
    if course.exams:
        flash("Cannot delete a course that has exams.", "danger")
    else:
        db.session.delete(course)
        db.session.commit()
        flash("Course deleted.", "success")
    return redirect(url_for("admin.courses"))


# ---------- exams ----------

@admin_bp.route("/exams")
@role_required("admin")
def exams():
    q = request.args.get("q", "").strip()
    status = request.args.get("status", "")
    query = Exam.query.join(Course)
    if q:
        query = query.filter(or_(
            Exam.name.ilike(f"%{q}%"), Course.code.ilike(f"%{q}%"), Exam.id == parse_int(q, -1)
        ))
    if status:
        query = query.filter(Exam.status == status)
    exam_list = query.order_by(Exam.created_at.desc()).all()
    return render_template("admin/exams.html", exams=exam_list, q=q, status=status)


# R14: exam dates must be in order and numeric fields must be positive
def read_exam_form(form):
    errors = []
    data = {
        "course_id": parse_int(form.get("course_id")),
        "name": form.get("name", "").strip(),
        "exam_type": form.get("exam_type", "").strip(),
        "description": form.get("description", "").strip(),
        "duration": parse_int(form.get("duration")),
        "max_marks": parse_float(form.get("max_marks")),
        "slot_creation_start": parse_date(form.get("slot_creation_start")),
        "slot_creation_end": parse_date(form.get("slot_creation_end")),
        "booking_start": parse_date(form.get("booking_start")),
        "booking_end": parse_date(form.get("booking_end")),
    }
    if not data["course_id"] or not data["name"] or not data["exam_type"]:
        errors.append("Course, name and exam type are required.")
    if not data["duration"] or data["duration"] <= 0:
        errors.append("Duration must be a positive number of minutes.")
    if not data["max_marks"] or data["max_marks"] <= 0:
        errors.append("Max marks must be positive.")
    dates = [data["slot_creation_start"], data["slot_creation_end"], data["booking_start"], data["booking_end"]]
    if not all(dates):
        errors.append("All four dates are required.")
    elif not (dates[0] <= dates[1] <= dates[2] <= dates[3]):
        errors.append("Dates must be in order: slot creation start/end, then booking start/end.")
    return data, errors


@admin_bp.route("/exams/new", methods=["GET", "POST"])
@admin_bp.route("/exams/<int:exam_id>/edit", methods=["GET", "POST"])
@role_required("admin")
def exam_form(exam_id=None):
    exam = db.get_or_404(Exam, exam_id) if exam_id else None
    courses_list = Course.query.order_by(Course.code).all()

    if request.method == "POST":
        data, errors = read_exam_form(request.form)
        if errors:
            for e in errors:
                flash(e, "danger")
            return redirect(request.url)

        if exam is None:
            exam = Exam(**data, status="Draft")
            db.session.add(exam)
            flash("Exam created.", "success")
        else:
            for key, value in data.items():
                setattr(exam, key, value)
            flash("Exam updated.", "success")

        db.session.commit()
        return redirect(url_for("admin.exam_detail", exam_id=exam.id))

    return render_template("admin/exam_form.html", exam=exam, courses=courses_list)


@admin_bp.route("/exams/<int:exam_id>")
@role_required("admin")
def exam_detail(exam_id):
    exam = db.get_or_404(Exam, exam_id)
    examiners = User.query.filter_by(role="examiner", status="Active").all()
    return render_template("admin/exam_detail.html", exam=exam, examiners=examiners)


VALID_TRANSITIONS = {
    "Draft": "Slot Creation",
    "Slot Creation": "Draft",
    "Booking Open": "Closed",
}


# Moves an exam through its timeline; "Completed" also closes its open slots
@admin_bp.route("/exams/<int:exam_id>/status", methods=["POST"])
@role_required("admin")
def exam_status(exam_id):
    exam = db.get_or_404(Exam, exam_id)
    new_status = request.form.get("status")
    valid = ["Draft", "Slot Creation", "Booking Open", "Closed", "Completed"]
    if new_status not in valid:
        flash("Unknown status.", "danger")
        return redirect(url_for("admin.exam_detail", exam_id=exam.id))

    exam.status = new_status
    if new_status == "Completed":
        for slot in exam.slots:
            if slot.status not in ("Cancelled",):
                slot.status = "Completed"
    db.session.commit()
    flash(f"Exam status set to {new_status}.", "success")
    return redirect(url_for("admin.exam_detail", exam_id=exam.id))


# Assigns examiners to an exam; an examiner who already created slots stays assigned
@admin_bp.route("/exams/<int:exam_id>/assign", methods=["POST"])
@role_required("admin")
def exam_assign(exam_id):
    exam = db.get_or_404(Exam, exam_id)
    checked_ids = {parse_int(v) for v in request.form.getlist("examiner_ids")}
    keep_ids = {s.examiner_id for s in exam.slots}
    final_ids = checked_ids | keep_ids
    exam.examiners = User.query.filter(User.id.in_(final_ids)).all() if final_ids else []
    db.session.commit()
    flash("Examiner assignment updated.", "success")
    return redirect(url_for("admin.exam_detail", exam_id=exam.id))


# R16: an exam with bookings cannot be removed
@admin_bp.route("/exams/<int:exam_id>/delete", methods=["POST"])
@role_required("admin")
def exam_delete(exam_id):
    exam = db.get_or_404(Exam, exam_id)
    if Booking.query.filter_by(exam_id=exam.id).count() > 0:
        flash("Cannot delete an exam that has bookings.", "danger")
    else:
        db.session.delete(exam)
        db.session.commit()
        flash("Exam deleted.", "success")
    return redirect(url_for("admin.exams"))


# Toggles whether students can see their marks for this exam (R13)
@admin_bp.route("/exams/<int:exam_id>/publish", methods=["POST"])
@role_required("admin")
def exam_publish(exam_id):
    exam = db.get_or_404(Exam, exam_id)
    exam.results_published = not exam.results_published
    db.session.commit()
    flash("Results published." if exam.results_published else "Results unpublished.", "success")
    return redirect(url_for("admin.exam_detail", exam_id=exam.id))


# ---------- rubrics ----------

# R15: true once at least one booking for this exam has been evaluated
def exam_has_evaluations(exam):
    return any(b.evaluation for b in Booking.query.filter_by(exam_id=exam.id).all())


# R15: rubric marks can't exceed the exam's max marks, weightage can't exceed 100%
def read_rubric_form(exam, form, exclude_rubric_id=None):
    errors = []
    criterion = form.get("criterion", "").strip()
    max_marks = parse_float(form.get("max_marks"))
    weightage = parse_float(form.get("weightage"))
    description = form.get("description", "").strip()

    if not criterion or not max_marks or max_marks <= 0:
        errors.append("Criterion and a positive max marks are required.")
    if weightage is None or weightage <= 0:
        errors.append("Weightage must be a positive percentage.")

    other_rubrics = [r for r in exam.rubrics if r.id != exclude_rubric_id]
    if max_marks and sum(r.max_marks for r in other_rubrics) + max_marks > exam.max_marks:
        errors.append("Sum of rubric max marks cannot exceed the exam's max marks.")
    if weightage and sum(r.weightage for r in other_rubrics) + weightage > 100:
        errors.append("Sum of rubric weightage cannot exceed 100%.")

    return {"criterion": criterion, "max_marks": max_marks, "weightage": weightage, "description": description}, errors


@admin_bp.route("/exams/<int:exam_id>/rubrics/add", methods=["POST"])
@role_required("admin")
def rubric_add(exam_id):
    exam = db.get_or_404(Exam, exam_id)
    if exam_has_evaluations(exam):
        flash("Rubrics are locked: this exam already has evaluations.", "danger")
        return redirect(url_for("admin.exam_detail", exam_id=exam.id))

    data, errors = read_rubric_form(exam, request.form)
    if errors:
        for e in errors:
            flash(e, "danger")
        return redirect(url_for("admin.exam_detail", exam_id=exam.id))

    db.session.add(Rubric(exam_id=exam.id, **data))
    db.session.commit()
    flash("Rubric added.", "success")
    return redirect(url_for("admin.exam_detail", exam_id=exam.id))


@admin_bp.route("/rubrics/<int:rubric_id>/edit", methods=["GET", "POST"])
@role_required("admin")
def rubric_edit(rubric_id):
    rubric = db.get_or_404(Rubric, rubric_id)
    exam = rubric.exam
    if exam_has_evaluations(exam):
        flash("Rubrics are locked: this exam already has evaluations.", "danger")
        return redirect(url_for("admin.exam_detail", exam_id=exam.id))

    if request.method == "POST":
        data, errors = read_rubric_form(exam, request.form, exclude_rubric_id=rubric.id)
        if errors:
            for e in errors:
                flash(e, "danger")
            return redirect(request.url)
        rubric.criterion, rubric.max_marks = data["criterion"], data["max_marks"]
        rubric.weightage, rubric.description = data["weightage"], data["description"]
        db.session.commit()
        flash("Rubric updated.", "success")
        return redirect(url_for("admin.exam_detail", exam_id=exam.id))

    return render_template("admin/rubric_form.html", rubric=rubric, exam=exam)


@admin_bp.route("/rubrics/<int:rubric_id>/delete", methods=["POST"])
@role_required("admin")
def rubric_delete(rubric_id):
    rubric = db.get_or_404(Rubric, rubric_id)
    exam = rubric.exam
    if exam_has_evaluations(exam):
        flash("Rubrics are locked: this exam already has evaluations.", "danger")
    else:
        db.session.delete(rubric)
        db.session.commit()
        flash("Rubric removed.", "success")
    return redirect(url_for("admin.exam_detail", exam_id=exam.id))


# ---------- examiners ----------

@admin_bp.route("/examiners")
@role_required("admin")
def examiners():
    q = request.args.get("q", "").strip()
    status = request.args.get("status", "")
    query = User.query.filter_by(role="examiner")
    if q:
        query = query.filter(or_(User.name.ilike(f"%{q}%"), User.email.ilike(f"%{q}%")))
    if status:
        query = query.filter_by(status=status)
    examiner_list = query.order_by(User.name).all()
    return render_template("admin/examiners.html", examiners=examiner_list, q=q, status=status)


# Admin adds an examiner directly as Active, or edits one (password optional on edit)
@admin_bp.route("/examiners/new", methods=["GET", "POST"])
@admin_bp.route("/examiners/<int:user_id>/edit", methods=["GET", "POST"])
@role_required("admin")
def examiner_form(user_id=None):
    examiner = db.get_or_404(User, user_id) if user_id else None

    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        phone = request.form.get("phone", "").strip()
        department = request.form.get("department", "").strip()
        designation = request.form.get("designation", "").strip()
        password = request.form.get("password", "")

        if not name or not email:
            flash("Name and email are required.", "danger")
            return redirect(request.url)

        existing = User.query.filter_by(email=email).first()
        if existing and (not examiner or existing.id != examiner.id):
            flash("That email is already registered.", "danger")
            return redirect(request.url)

        if examiner is None:
            if not password or len(password) < 6:
                flash("Password must be at least 6 characters.", "danger")
                return redirect(request.url)
            examiner = User(
                name=name, email=email, role="examiner", status="Active",
                password_hash=generate_password_hash(password),
            )
            db.session.add(examiner)
            flash("Examiner added.", "success")
        else:
            if password:
                if len(password) < 6:
                    flash("Password must be at least 6 characters.", "danger")
                    return redirect(request.url)
                examiner.password_hash = generate_password_hash(password)
            flash("Examiner updated.", "success")

        examiner.name, examiner.email = name, email
        examiner.phone, examiner.department, examiner.designation = phone, department, designation
        db.session.commit()
        return redirect(url_for("admin.examiners"))

    return render_template("admin/examiner_form.html", examiner=examiner)


@admin_bp.route("/examiners/<int:user_id>")
@role_required("admin")
def examiner_detail(user_id):
    examiner = db.get_or_404(User, user_id)
    if examiner.role != "examiner":
        flash("Not an examiner.", "danger")
        return redirect(url_for("admin.examiners"))
    return render_template("admin/examiner_detail.html", examiner=examiner)


# Approve (Active) or reject/deactivate any non-admin user
@admin_bp.route("/users/<int:user_id>/status", methods=["POST"])
@role_required("admin")
def user_status(user_id):
    user = db.get_or_404(User, user_id)
    if user.role == "admin":
        flash("Cannot change the admin account.", "danger")
        return redirect(url_for("admin.dashboard"))

    new_status = request.form.get("status")
    if new_status not in ("Active", "Deactivated"):
        flash("Unknown status.", "danger")
        return redirect(url_for("admin.dashboard"))

    user.status = new_status
    db.session.commit()
    flash(f"{user.name} is now {new_status}.", "success")

    next_url = request.form.get("next")
    return redirect(next_url or url_for("admin.dashboard"))


# ---------- students ----------

@admin_bp.route("/students")
@role_required("admin")
def students():
    q = request.args.get("q", "").strip()
    query = User.query.filter_by(role="student")
    if q:
        query = query.filter(or_(
            User.name.ilike(f"%{q}%"), User.email.ilike(f"%{q}%"),
            User.roll_no.ilike(f"%{q}%"), User.id == parse_int(q, -1)
        ))
    student_list = query.order_by(User.name).all()
    return render_template("admin/students.html", students=student_list, q=q)


@admin_bp.route("/students/<int:user_id>")
@role_required("admin")
def student_detail(user_id):
    student = db.get_or_404(User, user_id)
    if student.role != "student":
        flash("Not a student.", "danger")
        return redirect(url_for("admin.students"))
    bookings = Booking.query.filter_by(student_id=student.id).order_by(Booking.booked_at.desc()).all()
    return render_template("admin/student_detail.html", student=student, bookings=bookings)


# ---------- slots ----------

@admin_bp.route("/slots")
@role_required("admin")
def slots():
    exam_id = parse_int(request.args.get("exam_id"))
    status = request.args.get("status", "")
    query = Slot.query
    if exam_id:
        query = query.filter_by(exam_id=exam_id)
    if status:
        query = query.filter_by(status=status)
    slot_list = query.order_by(Slot.date.desc()).all()
    exams_list = Exam.query.order_by(Exam.name).all()
    return render_template("admin/slots.html", slots=slot_list, exams=exams_list, exam_id=exam_id, status=status)


# R18: the new examiner must be Active and free of clashes; they get auto-assigned to the exam
@admin_bp.route("/slots/<int:slot_id>/change-examiner", methods=["GET", "POST"])
@role_required("admin")
def slot_change_examiner(slot_id):
    slot = db.get_or_404(Slot, slot_id)
    candidates = User.query.filter_by(role="examiner", status="Active").all()

    if request.method == "POST":
        new_examiner_id = parse_int(request.form.get("examiner_id"))
        new_examiner = db.get_or_404(User, new_examiner_id)
        if new_examiner.status != "Active":
            flash("New examiner must be Active.", "danger")
            return redirect(request.url)
        if has_clash(new_examiner.id, slot.date, slot.start_time, slot.end_time, exclude_slot_id=slot.id):
            flash("New examiner already has a clashing slot at that time.", "danger")
            return redirect(request.url)

        slot.examiner_id = new_examiner.id
        if slot.exam not in new_examiner.assigned_exams:
            slot.exam.examiners.append(new_examiner)

        for booking in slot.active_bookings():
            add_log(booking.id, "Examiner Changed", f"New examiner: {new_examiner.name}", done_by=current_user)

        db.session.commit()
        flash("Examiner changed for this slot.", "success")
        return redirect(url_for("admin.slots"))

    return render_template("admin/change_examiner.html", slot=slot, candidates=candidates)


# Cancels a slot and all its active bookings, refused if anyone has already been evaluated
@admin_bp.route("/slots/<int:slot_id>/cancel", methods=["POST"])
@role_required("admin")
def slot_cancel(slot_id):
    slot = db.get_or_404(Slot, slot_id)
    if any(b.evaluation for b in slot.active_bookings()):
        flash("Cannot cancel a slot that already has evaluated bookings.", "danger")
        return redirect(url_for("admin.slots"))

    for booking in slot.active_bookings():
        booking.status = "Cancelled"
        booking.cancelled_at = date.today()
        add_log(booking.id, "Cancelled", "Slot cancelled by admin", done_by=current_user)

    slot.available_seats = 0
    slot.status = "Cancelled"
    db.session.commit()
    flash("Slot cancelled.", "success")
    return redirect(url_for("admin.slots"))


# ---------- bookings ----------

def filtered_bookings():
    q = request.args.get("q", "").strip()
    exam_id = parse_int(request.args.get("exam_id"))
    status = request.args.get("status", "")

    query = Booking.query.join(User, Booking.student_id == User.id)
    if q:
        query = query.filter(or_(
            User.name.ilike(f"%{q}%"), User.roll_no.ilike(f"%{q}%"), Booking.id == parse_int(q, -1)
        ))
    if exam_id:
        query = query.filter(Booking.exam_id == exam_id)
    if status:
        query = query.filter(Booking.status == status)
    return query.order_by(Booking.booked_at.desc()).all()


@admin_bp.route("/bookings")
@role_required("admin")
def bookings():
    booking_list = filtered_bookings()
    exams_list = Exam.query.order_by(Exam.name).all()
    return render_template(
        "admin/bookings.html", bookings=booking_list, exams=exams_list,
        q=request.args.get("q", ""), exam_id=request.args.get("exam_id", ""), status=request.args.get("status", ""),
    )


@admin_bp.route("/bookings/export")
@role_required("admin")
def bookings_export():
    booking_list = filtered_bookings()
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["Booking ID", "Student", "Roll No", "Exam", "Slot Date", "Status", "Booked At"])
    for b in booking_list:
        writer.writerow([b.id, b.student.name, b.student.roll_no, b.exam.name, b.slot.date, b.status, b.booked_at])
    return Response(buffer.getvalue(), mimetype="text/csv",
                     headers={"Content-Disposition": "attachment; filename=bookings.csv"})


@admin_bp.route("/bookings/<int:booking_id>")
@role_required("admin")
def booking_detail(booking_id):
    booking = db.get_or_404(Booking, booking_id)
    return render_template("admin/booking_detail.html", booking=booking)


# R17: move a Booked, unevaluated booking to a different Available slot of the same exam
@admin_bp.route("/bookings/<int:booking_id>/reschedule", methods=["GET", "POST"])
@role_required("admin")
def booking_reschedule(booking_id):
    booking = db.get_or_404(Booking, booking_id)
    if booking.status != "Booked" or booking.evaluation:
        flash("Only a booked, unevaluated booking can be rescheduled.", "danger")
        return redirect(url_for("admin.booking_detail", booking_id=booking.id))

    valid_slots = Slot.query.filter(
        Slot.exam_id == booking.exam_id, Slot.id != booking.slot_id,
        Slot.status == "Available", Slot.available_seats > 0,
    ).all()

    if request.method == "POST":
        new_slot_id = parse_int(request.form.get("slot_id"))
        new_slot = db.get_or_404(Slot, new_slot_id)
        if new_slot.exam_id != booking.exam_id or new_slot.id == booking.slot_id:
            flash("Target slot must be a different slot of the same exam.", "danger")
            return redirect(request.url)
        if new_slot.status != "Available" or new_slot.available_seats <= 0:
            flash("Target slot has no seats available.", "danger")
            return redirect(request.url)

        old_slot = booking.slot
        old_slot.available_seats += 1
        refresh_slot_status(old_slot)

        new_slot.available_seats -= 1
        refresh_slot_status(new_slot)

        booking.slot_id = new_slot.id
        add_log(booking.id, "Rescheduled", f"Moved to slot #{new_slot.id}", done_by=current_user)
        db.session.commit()
        flash("Booking rescheduled.", "success")
        return redirect(url_for("admin.booking_detail", booking_id=booking.id))

    return render_template("admin/reschedule.html", booking=booking, valid_slots=valid_slots)


@admin_bp.route("/bookings/<int:booking_id>/cancel", methods=["POST"])
@role_required("admin")
def booking_cancel(booking_id):
    booking = db.get_or_404(Booking, booking_id)
    if booking.status != "Booked":
        flash("Only a booked booking can be cancelled.", "danger")
        return redirect(url_for("admin.booking_detail", booking_id=booking.id))

    booking.status = "Cancelled"
    booking.cancelled_at = date.today()
    booking.slot.available_seats += 1
    refresh_slot_status(booking.slot)
    add_log(booking.id, "Cancelled", "Cancelled by admin", done_by=current_user)
    db.session.commit()
    flash("Booking cancelled.", "success")
    return redirect(url_for("admin.bookings"))


# ---------- search ----------

# One search box that looks across students, examiners, exams and bookings by name or ID
@admin_bp.route("/search")
@role_required("admin")
def search():
    q = request.args.get("q", "").strip()
    results = {"students": [], "examiners": [], "exams": [], "bookings": []}
    if q:
        qid = parse_int(q, -1)
        results["students"] = User.query.filter(
            User.role == "student", or_(User.name.ilike(f"%{q}%"), User.id == qid)
        ).all()
        results["examiners"] = User.query.filter(
            User.role == "examiner", or_(User.name.ilike(f"%{q}%"), User.id == qid)
        ).all()
        results["exams"] = Exam.query.filter(or_(Exam.name.ilike(f"%{q}%"), Exam.id == qid)).all()
        results["bookings"] = Booking.query.filter(Booking.id == qid).all()
    return render_template("admin/search.html", q=q, results=results)
