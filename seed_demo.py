from datetime import date, timedelta, time

from werkzeug.security import generate_password_hash

from app import create_app
from models import (
    db, User, Course, Exam, Rubric, Slot, Booking, Evaluation, EvaluationScore, BookingLog
)

PASSWORD = "pass123"
today = date.today()


def make_user(**kwargs):
    kwargs["password_hash"] = generate_password_hash(PASSWORD)
    user = User(**kwargs)
    db.session.add(user)
    return user


def run():
    app = create_app()
    with app.app_context():
        db.drop_all()
        db.create_all()

        admin = make_user(name="Admin", email="admin@emp.com", role="admin", status="Active")
        admin.password_hash = generate_password_hash("admin123")

        ex1 = make_user(name="Dr. Rao", email="rao@emp.com", role="examiner", status="Active", designation="Professor")
        ex2 = make_user(name="Dr. Iyer", email="iyer@emp.com", role="examiner", status="Active", designation="Associate Professor")
        ex3 = make_user(name="Dr. Singh", email="singh@emp.com", role="examiner", status="Pending", designation="Assistant Professor")

        st1 = make_user(name="Asha", email="asha@emp.com", role="student", status="Active", roll_no="21F1001")
        st2 = make_user(name="Bala", email="bala@emp.com", role="student", status="Active", roll_no="21F1002")
        st3 = make_user(name="Chitra", email="chitra@emp.com", role="student", status="Active", roll_no="21F1003")
        st4 = make_user(name="Dev", email="dev@emp.com", role="student", status="Active", roll_no="21F1004")

        c1 = Course(code="MAD1", name="Modern Application Development I", credits=4)
        c2 = Course(code="DBMS", name="Database Management Systems", credits=4)
        c3 = Course(code="PDSA", name="Programming, Data Structures and Algorithms", credits=4)
        db.session.add_all([c1, c2, c3])
        db.session.flush()

        # Exam 1: Slot Creation open now
        exam1 = Exam(
            course_id=c1.id, name="MAD1 Project Viva", exam_type="Viva", duration=15, max_marks=20,
            slot_creation_start=today - timedelta(days=1), slot_creation_end=today + timedelta(days=5),
            booking_start=today + timedelta(days=6), booking_end=today + timedelta(days=10),
            status="Slot Creation",
        )
        # Exam 2: Booking Open, with 2 slots already created
        exam2 = Exam(
            course_id=c2.id, name="DBMS Practical", exam_type="Practical", duration=20, max_marks=30,
            slot_creation_start=today - timedelta(days=10), slot_creation_end=today - timedelta(days=3),
            booking_start=today - timedelta(days=2), booking_end=today + timedelta(days=4),
            status="Booking Open",
        )
        # Exam 3: Closed, held a week ago, with bookings and one evaluation
        exam3 = Exam(
            course_id=c3.id, name="PDSA Assessment", exam_type="Assessment", duration=30, max_marks=50,
            slot_creation_start=today - timedelta(days=20), slot_creation_end=today - timedelta(days=15),
            booking_start=today - timedelta(days=14), booking_end=today - timedelta(days=8),
            status="Closed",
        )
        # Exam 4: Draft, not started
        exam4 = Exam(
            course_id=c1.id, name="MAD1 Project Demo", exam_type="Project Demo", duration=15, max_marks=20,
            slot_creation_start=today + timedelta(days=10), slot_creation_end=today + timedelta(days=15),
            booking_start=today + timedelta(days=16), booking_end=today + timedelta(days=20),
            status="Draft",
        )
        db.session.add_all([exam1, exam2, exam3, exam4])
        db.session.flush()

        exam1.examiners = [ex1, ex2]
        exam2.examiners = [ex1, ex2]
        exam3.examiners = [ex1]
        exam4.examiners = [ex2]

        db.session.add_all([
            Rubric(exam_id=exam3.id, criterion="Correctness", max_marks=30, weightage=60),
            Rubric(exam_id=exam3.id, criterion="Explanation", max_marks=20, weightage=40),
            Rubric(exam_id=exam2.id, criterion="Queries", max_marks=15, weightage=50),
            Rubric(exam_id=exam2.id, criterion="Schema Design", max_marks=15, weightage=50),
        ])
        db.session.flush()

        # Exam 2: two slots with seats, one booking each (none evaluated)
        slot2a = Slot(
            exam_id=exam2.id, examiner_id=ex1.id, date=today + timedelta(days=1),
            start_time=time(10, 0), end_time=time(10, 30), venue="Lab 1",
            capacity=2, available_seats=1, status="Available",
        )
        slot2b = Slot(
            exam_id=exam2.id, examiner_id=ex2.id, date=today + timedelta(days=2),
            start_time=time(11, 0), end_time=time(11, 30), venue="Lab 2",
            capacity=2, available_seats=2, status="Available",
        )
        db.session.add_all([slot2a, slot2b])
        db.session.flush()

        booking_exam2 = Booking(student_id=st1.id, slot_id=slot2a.id, exam_id=exam2.id, status="Booked")
        db.session.add(booking_exam2)
        db.session.flush()
        db.session.add(BookingLog(booking_id=booking_exam2.id, action="Booked", details="Seed data", done_by=st1.id))

        # Exam 3: one slot, three bookings, one evaluated
        slot3 = Slot(
            exam_id=exam3.id, examiner_id=ex1.id, date=today - timedelta(days=9),
            start_time=time(9, 0), end_time=time(10, 0), venue="Room 101",
            capacity=3, available_seats=0, status="Full",
        )
        db.session.add(slot3)
        db.session.flush()

        b1 = Booking(student_id=st2.id, slot_id=slot3.id, exam_id=exam3.id, status="Completed")
        b2 = Booking(student_id=st3.id, slot_id=slot3.id, exam_id=exam3.id, status="Booked")
        b3 = Booking(student_id=st4.id, slot_id=slot3.id, exam_id=exam3.id, status="Booked")
        db.session.add_all([b1, b2, b3])
        db.session.flush()

        rubrics3 = Rubric.query.filter_by(exam_id=exam3.id).all()
        evaluation = Evaluation(booking_id=b1.id, examiner_id=ex1.id, remarks="Good understanding of concepts.")
        db.session.add(evaluation)
        db.session.flush()
        evaluation.scores = [
            EvaluationScore(evaluation_id=evaluation.id, rubric_id=rubrics3[0].id, marks=25),
            EvaluationScore(evaluation_id=evaluation.id, rubric_id=rubrics3[1].id, marks=15),
        ]
        evaluation.total_marks = 40
        exam3.results_published = True

        for b in (b1, b2, b3):
            db.session.add(BookingLog(booking_id=b.id, action="Booked", details="Seed data", done_by=b.student_id))
        db.session.add(BookingLog(booking_id=b1.id, action="Evaluated", details="Total marks: 40", done_by=ex1.id))

        db.session.commit()
        print("Demo data created. All demo users' password is:", PASSWORD, "(admin password: admin123)")


if __name__ == "__main__":
    run()
