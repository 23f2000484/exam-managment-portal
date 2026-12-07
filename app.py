import os
from datetime import date
from flask import Flask
from flask_login import LoginManager
from werkzeug.security import generate_password_hash

from models import db, User
from controllers.auth import auth
from controllers.admin import admin_bp
from controllers.examiner import examiner_bp
from controllers.student import student_bp
from controllers.api import api_bp

BASE_DIR = os.path.abspath(os.path.dirname(__file__))

login_manager = LoginManager()
login_manager.login_view = "auth.login"


def create_admin():
    # The admin account always exists; there is no admin registration form.
    admin = User.query.filter_by(email="admin@emp.com").first()
    if not admin:
        admin = User(
            name="Admin",
            email="admin@emp.com",
            password_hash=generate_password_hash("admin123"),
            role="admin",
            status="Active",
        )
        db.session.add(admin)
        db.session.commit()


def create_app():
    app = Flask(__name__)
    app.config["SECRET_KEY"] = "emp-dev-secret-key"
    app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///" + os.path.join(BASE_DIR, "emp.db")
    app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

    db.init_app(app)
    login_manager.init_app(app)

    app.register_blueprint(auth)
    app.register_blueprint(admin_bp)
    app.register_blueprint(examiner_bp)
    app.register_blueprint(student_bp)
    app.register_blueprint(api_bp)

    with app.app_context():
        db.create_all()
        create_admin()

    # Makes today's date available to every template as {{ today }}
    @app.context_processor
    def inject_today():
        return {"today": date.today()}

    return app


@login_manager.user_loader
def load_user(user_id):
    return User.query.get(int(user_id))


app = create_app()

if __name__ == "__main__":
    app.run(debug=True)
