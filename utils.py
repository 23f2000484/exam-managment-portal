from functools import wraps
from datetime import datetime

from flask import redirect, url_for, flash
from flask_login import current_user

from models import db, BookingLog


# R1: only a logged-in user with the matching role may reach the wrapped route;
# a Pending examiner is sent to the waiting page instead of their dashboard
def role_required(role):
    def decorator(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if not current_user.is_authenticated:
                flash("Please log in to continue.", "warning")
                return redirect(url_for("auth.login"))
            if current_user.role != role:
                flash("You are not allowed to view that page.", "danger")
                return redirect(url_for("auth.home"))
            if role == "examiner" and current_user.status != "Active":
                return redirect(url_for("auth.pending"))
            return view(*args, **kwargs)
        return wrapped
    return decorator


def parse_date(value):
    if not value:
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError:
        return None


def parse_time(value):
    if not value:
        return None
    try:
        return datetime.strptime(value, "%H:%M").time()
    except ValueError:
        return None


def parse_int(value, default=None):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def parse_float(value, default=None):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


# R19: every change to a booking is written to booking_log so history is never lost
def add_log(booking_id, action, details="", done_by=None):
    log = BookingLog(
        booking_id=booking_id,
        action=action,
        details=details,
        done_by=done_by.id if done_by else None,
    )
    db.session.add(log)


# R4/R18: true if the examiner already has a non-cancelled slot that overlaps
# this date/time range (two ranges overlap when start < other.end and other.start < end)
def has_clash(examiner_id, date, start_time, end_time, exclude_slot_id=None):
    from models import Slot
    query = Slot.query.filter(
        Slot.examiner_id == examiner_id,
        Slot.date == date,
        Slot.status != "Cancelled",
    )
    if exclude_slot_id:
        query = query.filter(Slot.id != exclude_slot_id)
    for slot in query.all():
        if start_time < slot.end_time and slot.start_time < end_time:
            return True
    return False


# R8: keep a slot's status in sync with its remaining seats
def refresh_slot_status(slot):
    if slot.status in ("Cancelled", "Completed"):
        return
    slot.status = "Full" if slot.available_seats <= 0 else "Available"
