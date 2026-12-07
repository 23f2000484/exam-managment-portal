from datetime import datetime, date
from flask_sqlalchemy import SQLAlchemy
from flask_login import UserMixin

db = SQLAlchemy()

# Link table: which examiners are assigned to which exam (many-to-many)
exam_examiners = db.Table(
    "exam_examiners",
    db.Column("exam_id", db.Integer, db.ForeignKey("exam.id"), primary_key=True),
    db.Column("examiner_id", db.Integer, db.ForeignKey("user.id"), primary_key=True),
)


class User(db.Model, UserMixin):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(20), nullable=False)  # admin / examiner / student
    phone = db.Column(db.String(20))
    department = db.Column(db.String(120))
    designation = db.Column(db.String(120))  # examiners only
    roll_no = db.Column(db.String(30), unique=True)  # students only
    status = db.Column(db.String(20), default="Active")  # Pending / Active / Deactivated
    created_at = db.Column(db.DateTime, default=datetime.now)

    slots = db.relationship("Slot", backref="examiner", lazy=True)
    bookings = db.relationship("Booking", backref="student", lazy=True)

    @property
    def is_active(self):
        return self.status != "Deactivated"


class Course(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(30), unique=True, nullable=False)
    name = db.Column(db.String(120), nullable=False)
    description = db.Column(db.Text)
    credits = db.Column(db.Integer, default=4)
    status = db.Column(db.String(20), default="Active")  # Active / Inactive
    created_at = db.Column(db.DateTime, default=datetime.now)

    exams = db.relationship("Exam", backref="course", lazy=True)


class Exam(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    course_id = db.Column(db.Integer, db.ForeignKey("course.id"), nullable=False)
    name = db.Column(db.String(120), nullable=False)
    exam_type = db.Column(db.String(30), nullable=False)  # Viva / Practical / Project Demo / Assessment
    description = db.Column(db.Text)
    duration = db.Column(db.Integer, nullable=False)  # minutes
    max_marks = db.Column(db.Float, nullable=False)
    slot_creation_start = db.Column(db.Date, nullable=False)
    slot_creation_end = db.Column(db.Date, nullable=False)
    booking_start = db.Column(db.Date, nullable=False)
    booking_end = db.Column(db.Date, nullable=False)
    status = db.Column(db.String(30), default="Draft")  # Draft/Slot Creation/Booking Open/Closed/Completed
    results_published = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=datetime.now)

    rubrics = db.relationship("Rubric", backref="exam", cascade="all, delete-orphan", lazy=True)
    slots = db.relationship("Slot", backref="exam", cascade="all, delete-orphan", lazy=True)
    examiners = db.relationship(
        "User", secondary=exam_examiners, backref=db.backref("assigned_exams", lazy=True), lazy=True
    )

    # Slot creation window: status must be "Slot Creation" and today inside the dates
    def slot_creation_open(self):
        today = date.today()
        return self.status == "Slot Creation" and self.slot_creation_start <= today <= self.slot_creation_end

    # Booking window: status must be "Booking Open" and today inside the dates
    def booking_open(self):
        today = date.today()
        return self.status == "Booking Open" and self.booking_start <= today <= self.booking_end

    # True once booking has begun (by status or by date), used to lock slots/rubrics
    def booking_started(self):
        today = date.today()
        return self.status in ("Booking Open", "Closed", "Completed") or today >= self.booking_start

    # Sum of this exam's rubric max_marks, used to validate rubric totals
    def total_rubric_marks(self):
        return sum(r.max_marks for r in self.rubrics)


class Rubric(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    exam_id = db.Column(db.Integer, db.ForeignKey("exam.id"), nullable=False)
    criterion = db.Column(db.String(120), nullable=False)
    max_marks = db.Column(db.Float, nullable=False)
    weightage = db.Column(db.Float, nullable=False)  # percent
    description = db.Column(db.Text)


class Slot(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    exam_id = db.Column(db.Integer, db.ForeignKey("exam.id"), nullable=False)
    examiner_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    date = db.Column(db.Date, nullable=False)
    start_time = db.Column(db.Time, nullable=False)
    end_time = db.Column(db.Time, nullable=False)
    venue = db.Column(db.String(120))
    capacity = db.Column(db.Integer, nullable=False)
    available_seats = db.Column(db.Integer, nullable=False)
    status = db.Column(db.String(20), default="Available")  # Available/Full/Cancelled/Completed
    created_at = db.Column(db.DateTime, default=datetime.now)

    bookings = db.relationship("Booking", backref="slot", lazy=True)

    # Bookings on this slot that are not cancelled, used for seat/clash checks
    def active_bookings(self):
        return [b for b in self.bookings if b.status != "Cancelled"]


class Booking(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    student_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    slot_id = db.Column(db.Integer, db.ForeignKey("slot.id"), nullable=False)
    exam_id = db.Column(db.Integer, db.ForeignKey("exam.id"), nullable=False)
    booked_at = db.Column(db.DateTime, default=datetime.now)
    status = db.Column(db.String(20), default="Booked")  # Booked/Cancelled/Completed
    cancelled_at = db.Column(db.DateTime)

    exam = db.relationship("Exam")
    evaluation = db.relationship("Evaluation", backref="booking", uselist=False)
    logs = db.relationship("BookingLog", backref="booking", order_by="BookingLog.created_at", lazy=True)


class Evaluation(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    booking_id = db.Column(db.Integer, db.ForeignKey("booking.id"), unique=True, nullable=False)
    examiner_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    total_marks = db.Column(db.Float)
    remarks = db.Column(db.Text)
    evaluated_at = db.Column(db.DateTime, default=datetime.now)

    scores = db.relationship("EvaluationScore", cascade="all, delete-orphan", lazy=True)
    examiner = db.relationship("User")


class EvaluationScore(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    evaluation_id = db.Column(db.Integer, db.ForeignKey("evaluation.id"), nullable=False)
    rubric_id = db.Column(db.Integer, db.ForeignKey("rubric.id"), nullable=False)
    marks = db.Column(db.Float, nullable=False)

    rubric = db.relationship("Rubric")


class BookingLog(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    booking_id = db.Column(db.Integer, db.ForeignKey("booking.id"), nullable=False)
    action = db.Column(db.String(60), nullable=False)  # Booked/Cancelled/Rescheduled/Examiner Changed/Evaluated
    details = db.Column(db.Text)
    done_by = db.Column(db.Integer, db.ForeignKey("user.id"))
    created_at = db.Column(db.DateTime, default=datetime.now)

    user = db.relationship("User")
