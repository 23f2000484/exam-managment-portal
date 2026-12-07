from flask import Blueprint, render_template, request, redirect, url_for, flash
from flask_login import login_user, logout_user, login_required, current_user
from werkzeug.security import generate_password_hash, check_password_hash

from models import db, User

auth = Blueprint("auth", __name__)

ROLE_DASHBOARD = {
    "admin": "admin.dashboard",
    "examiner": "examiner.dashboard",
    "student": "student.dashboard",
}


# Landing page for visitors; logged-in users go straight to their own dashboard
@auth.route("/")
def home():
    if current_user.is_authenticated:
        if current_user.role == "examiner" and current_user.status == "Pending":
            return redirect(url_for("auth.pending"))
        return redirect(url_for(ROLE_DASHBOARD[current_user.role]))
    return render_template("index.html")


# One login form shared by admin, examiner and student
@auth.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        user = User.query.filter_by(email=email).first()

        if not user or not check_password_hash(user.password_hash, password):
            flash("Invalid email or password.", "danger")
            return redirect(url_for("auth.login"))

        # R2: a deactivated account cannot log in
        if user.status == "Deactivated":
            flash("Your account has been deactivated. Contact the admin.", "danger")
            return redirect(url_for("auth.login"))

        login_user(user)
        if user.role == "examiner" and user.status == "Pending":
            return redirect(url_for("auth.pending"))
        flash(f"Welcome back, {user.name}.", "success")
        return redirect(url_for(ROLE_DASHBOARD[user.role]))

    return render_template("auth/login.html")


# Self-registration: students become Active immediately, examiners stay Pending
# until an admin approves them
@auth.route("/register/<role>", methods=["GET", "POST"])
def register(role):
    if role not in ("student", "examiner"):
        flash("Unknown registration type.", "danger")
        return redirect(url_for("auth.home"))

    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        confirm = request.form.get("confirm", "")
        phone = request.form.get("phone", "").strip()
        department = request.form.get("department", "").strip()

        if len(name) < 3:
            flash("Name must be at least 3 characters.", "danger")
            return redirect(request.url)
        if not email or not password:
            flash("Email and password are required.", "danger")
            return redirect(request.url)
        if len(password) < 6:
            flash("Password must be at least 6 characters.", "danger")
            return redirect(request.url)
        if password != confirm:
            flash("Passwords do not match.", "danger")
            return redirect(request.url)
        if User.query.filter_by(email=email).first():
            flash("That email is already registered.", "danger")
            return redirect(request.url)

        user = User(
            name=name,
            email=email,
            password_hash=generate_password_hash(password),
            role=role,
            phone=phone,
            department=department,
        )

        if role == "student":
            roll_no = request.form.get("roll_no", "").strip()
            if not roll_no:
                flash("Roll number is required.", "danger")
                return redirect(request.url)
            if User.query.filter_by(roll_no=roll_no).first():
                flash("That roll number is already registered.", "danger")
                return redirect(request.url)
            user.roll_no = roll_no
            user.status = "Active"
        else:
            user.designation = request.form.get("designation", "").strip()
            user.status = "Pending"

        db.session.add(user)
        db.session.commit()

        if role == "student":
            flash("Registration successful. You can now log in.", "success")
        else:
            flash("Registration received. Wait for admin approval before logging in.", "info")
        return redirect(url_for("auth.login"))

    return render_template("auth/register.html", role=role)


# Waiting room for examiners whose account has not been approved yet
@auth.route("/pending")
@login_required
def pending():
    return render_template("auth/pending.html")


@auth.route("/logout")
@login_required
def logout():
    logout_user()
    flash("Logged out.", "info")
    return redirect(url_for("auth.home"))
