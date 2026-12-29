from datetime import date
import io
import os

import mysql.connector
from flask import (
    Flask,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    session,
    url_for,
)
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash

from auth_utils import (
    VALID_ATTENDANCE_STATUSES,
    admin_required,
    close_db,
    compute_letter_grade,
    current_role,
    format_db_error,
    hash_password,
    home_endpoint_for_role,
    is_valid_date,
    is_valid_email,
    parse_positive_int,
    student_enrolled_in_course,
    teacher_owns_course,
    teacher_required,
)
from config import Config
from db import fetch_all_departments, get_db_connection
from init_db import init_database
from student_routes import student_bp
from teacher_routes import teacher_bp

app = Flask(__name__)
app.config.from_object(Config)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1)

# Register Teacher and Student LMS Blueprints
app.register_blueprint(teacher_bp)
app.register_blueprint(student_bp)

# Automatically ensure schema & sample seed data exist on startup (idempotent)
if Config.AUTO_INIT_DB and not os.environ.get("SKIP_STARTUP_DB_INIT"):
    try:
        init_database(seed_sample_data=True)
    except Exception as startup_err:
        print(f"[WARN] Startup DB initialization skipped: {startup_err}")


@app.context_processor
def inject_portal_context():
    return {
        "current_role": current_role(),
        "current_user_name": session.get("user_name") or session.get("admin_name") or "User",
        "current_user_id": session.get("user_id") or session.get("admin_id"),
    }


# =============================================================================
# Health Check & Public Auth Routes
# =============================================================================


@app.route("/health")
def health():
    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT 1")
        cursor.fetchone()
        return jsonify({"status": "ok", "database": "connected"}), 200
    except Exception as err:
        return jsonify({"status": "degraded", "error": str(err)}), 503
    finally:
        close_db(conn, cursor)


@app.route("/")
def index():
    role = current_role()
    if role:
        return redirect(url_for(home_endpoint_for_role(role)))
    return redirect(url_for("login"))


@app.route("/login", methods=["GET", "POST"])
def login():
    role = current_role()
    if role:
        return redirect(url_for(home_endpoint_for_role(role)))

    identifier = ""

    if request.method == "POST":
        identifier = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        explicit_role = request.form.get("role", "").strip().lower()
        roles_to_check = (
            (explicit_role,)
            if explicit_role in ("admin", "teacher", "student")
            else ("admin", "teacher", "student")
        )

        if not identifier or not password:
            flash("Please enter your username or email and password.", "error")
            return render_template("login.html", username=identifier)

        conn = None
        cursor = None
        try:
            conn = get_db_connection()
            cursor = conn.cursor(dictionary=True)

            if "admin" in roles_to_check:
                cursor.execute(
                    """
                    SELECT admin_id, username, password_hash, full_name
                    FROM admin
                    WHERE username = %s
                    """,
                    (identifier,),
                )
                admin = cursor.fetchone()
                if admin and admin["password_hash"] and check_password_hash(admin["password_hash"], password):
                    session.clear()
                    session["role"] = "admin"
                    session["user_id"] = admin["admin_id"]
                    session["user_name"] = admin["full_name"]
                    session["admin_id"] = admin["admin_id"]
                    session["admin_username"] = admin["username"]
                    session["admin_name"] = admin["full_name"]
                    flash(f"Welcome back, {admin['full_name']}.", "success")
                    return redirect(url_for("dashboard"))

            if "teacher" in roles_to_check:
                cursor.execute(
                    """
                    SELECT teacher_id, email, password_hash, full_name, department_id
                    FROM teachers
                    WHERE LOWER(email) = LOWER(%s)
                    """,
                    (identifier,),
                )
                teacher = cursor.fetchone()
                if teacher and teacher["password_hash"] and check_password_hash(teacher["password_hash"], password):
                    session.clear()
                    session["role"] = "teacher"
                    session["user_id"] = teacher["teacher_id"]
                    session["user_name"] = teacher["full_name"]
                    session["user_email"] = teacher["email"]
                    session["department_id"] = teacher["department_id"]
                    flash(f"Welcome back, {teacher['full_name']}.", "success")
                    return redirect(url_for("teacher.dashboard"))

            if "student" in roles_to_check:
                cursor.execute(
                    """
                    SELECT student_id, email, password_hash, full_name, department_id
                    FROM students
                    WHERE LOWER(email) = LOWER(%s)
                    """,
                    (identifier,),
                )
                student = cursor.fetchone()
                if student and student["password_hash"] and check_password_hash(student["password_hash"], password):
                    session.clear()
                    session["role"] = "student"
                    session["user_id"] = student["student_id"]
                    session["user_name"] = student["full_name"]
                    session["user_email"] = student["email"]
                    session["department_id"] = student["department_id"]
                    flash(f"Welcome back, {student['full_name']}.", "success")
                    return redirect(url_for("student.dashboard"))

            flash("Invalid username or email, or incorrect password. Please try again.", "error")
        except mysql.connector.Error as err:
            flash(format_db_error(err), "error")
        finally:
            close_db(conn, cursor)

        return render_template("login.html", username=identifier)

    return render_template("login.html", username="")


@app.route("/register", methods=["GET", "POST"])
def register():
    """Allow new students to self-register and auto-enroll in their department's courses."""
    role = current_role()
    if role:
        return redirect(url_for(home_endpoint_for_role(role)))

    departments_list = []
    form_data = {
        "full_name": "",
        "email": "",
        "phone": "",
        "department_id": "",
        "semester": "1",
    }

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        departments_list = fetch_all_departments(cursor)

        if request.method == "POST":
            form_data = {
                "full_name": request.form.get("full_name", "").strip(),
                "email": request.form.get("email", "").strip().lower(),
                "phone": request.form.get("phone", "").strip(),
                "department_id": request.form.get("department_id", "").strip(),
                "semester": request.form.get("semester", "1").strip(),
            }
            password = request.form.get("password", "")
            confirm_password = request.form.get("confirm_password", "")

            dept_id = parse_positive_int(form_data["department_id"])
            semester = parse_positive_int(form_data["semester"], min_val=1, max_val=12)

            if not form_data["full_name"] or not form_data["phone"]:
                flash("Full name and phone number are required.", "error")
            elif not is_valid_email(form_data["email"]):
                flash("Please provide a valid email address.", "error")
            elif dept_id is None:
                flash("Please select your department.", "error")
            elif semester is None:
                flash("Semester must be between 1 and 12.", "error")
            elif len(password) < 6:
                flash("Password must be at least 6 characters long.", "error")
            elif password != confirm_password:
                flash("Passwords do not match.", "error")
            else:
                try:
                    cursor.execute(
                        """
                        INSERT INTO students
                            (full_name, email, password_hash, phone, department_id, semester, enrollment_date)
                        VALUES (%s, %s, %s, %s, %s, %s, %s)
                        """,
                        (
                            form_data["full_name"],
                            form_data["email"],
                            hash_password(password),
                            form_data["phone"],
                            dept_id,
                            semester,
                            date.today().isoformat(),
                        ),
                    )
                    new_student_id = cursor.lastrowid
                    # Auto-enroll in courses belonging to the chosen department
                    cursor.execute(
                        "SELECT course_id FROM courses WHERE department_id = %s",
                        (dept_id,),
                    )
                    for course_row in cursor.fetchall():
                        cursor.execute(
                            """
                            INSERT IGNORE INTO enrollments (student_id, course_id, section)
                            VALUES (%s, %s, 'A')
                            """,
                            (new_student_id, course_row["course_id"]),
                        )
                    conn.commit()
                    flash("Registration successful! You can now sign in as a Student.", "success")
                    return redirect(url_for("login", role="student"))
                except mysql.connector.IntegrityError as err:
                    conn.rollback()
                    if err.errno == 1062:
                        flash("An account with this email already exists.", "error")
                    else:
                        flash(format_db_error(err), "error")
    except mysql.connector.Error as err:
        flash(format_db_error(err), "error")
    finally:
        close_db(conn, cursor)

    return render_template("register.html", departments=departments_list, form_data=form_data)


@app.route("/logout")
def logout():
    session.clear()
    flash("You have been logged out successfully.", "success")
    return redirect(url_for("login"))


# =============================================================================
# Protected File Downloads
# =============================================================================


@app.route("/files/assignment/<int:assignment_id>")
def download_assignment_file(assignment_id):
    role = current_role()
    uid = session.get("user_id")
    if not role:
        flash("Please sign in to download files.", "error")
        return redirect(url_for("login"))

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute(
            """
            SELECT assignment_id, course_id, teacher_id, attachment_name, attachment_mime, attachment_data
            FROM assignments
            WHERE assignment_id = %s
            """,
            (assignment_id,),
        )
        row = cursor.fetchone()
        if not row or not row["attachment_data"]:
            flash("Requested attachment was not found.", "error")
            return redirect(url_for(home_endpoint_for_role(role)))

        allowed = False
        if role == "admin":
            allowed = True
        elif role == "teacher" and teacher_owns_course(cursor, uid, row["course_id"]):
            allowed = True
        elif role == "student" and student_enrolled_in_course(cursor, uid, row["course_id"]):
            allowed = True

        if not allowed:
            flash("Access denied to this attachment.", "error")
            return redirect(url_for(home_endpoint_for_role(role)))

        return send_file(
            io.BytesIO(bytes(row["attachment_data"])),
            mimetype=row["attachment_mime"] or "application/octet-stream",
            as_attachment=True,
            download_name=row["attachment_name"] or "attachment",
        )
    except mysql.connector.Error as err:
        flash(format_db_error(err), "error")
        return redirect(url_for(home_endpoint_for_role(role)))
    finally:
        close_db(conn, cursor)


@app.route("/files/submission/<int:submission_id>")
def download_submission_file(submission_id):
    role = current_role()
    uid = session.get("user_id")
    if not role:
        flash("Please sign in to download submission files.", "error")
        return redirect(url_for("login"))

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute(
            """
            SELECT sub.submission_id, sub.student_id, sub.file_name, sub.file_mime, sub.file_data,
                   a.course_id
            FROM assignment_submissions sub
            INNER JOIN assignments a ON sub.assignment_id = a.assignment_id
            WHERE sub.submission_id = %s
            """,
            (submission_id,),
        )
        row = cursor.fetchone()
        if not row or not row["file_data"]:
            flash("Requested submission file was not found.", "error")
            return redirect(url_for(home_endpoint_for_role(role)))

        allowed = False
        if role == "admin":
            allowed = True
        elif role == "teacher" and teacher_owns_course(cursor, uid, row["course_id"]):
            allowed = True
        elif role == "student" and row["student_id"] == uid:
            allowed = True

        if not allowed:
            flash("Access denied to this submission file.", "error")
            return redirect(url_for(home_endpoint_for_role(role)))

        return send_file(
            io.BytesIO(bytes(row["file_data"])),
            mimetype=row["file_mime"] or "application/octet-stream",
            as_attachment=True,
            download_name=row["file_name"] or "submission",
        )
    except mysql.connector.Error as err:
        flash(format_db_error(err), "error")
        return redirect(url_for(home_endpoint_for_role(role)))
    finally:
        close_db(conn, cursor)


# =============================================================================
# Protected JSON API Endpoints
# =============================================================================


@app.route("/api/me")
def api_me():
    role = current_role()
    if not role:
        return jsonify({"error": "Authentication required."}), 401
    return jsonify(
        {
            "role": role,
            "user_id": session.get("user_id") or session.get("admin_id"),
            "name": session.get("user_name") or session.get("admin_name"),
            "email": session.get("user_email"),
        }
    )


@app.route("/api/admin/overview")
@admin_required
def api_admin_overview():
    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        counts = {}
        for table in (
            "students",
            "teachers",
            "departments",
            "courses",
            "teacher_courses",
            "enrollments",
            "attendance",
            "assignments",
            "assignment_submissions",
            "marks",
        ):
            cursor.execute(f"SELECT COUNT(*) AS cnt FROM {table}")
            counts[table] = cursor.fetchone()["cnt"]
        return jsonify({"counts": counts})
    except mysql.connector.Error as err:
        return jsonify({"error": format_db_error(err)}), 500
    finally:
        close_db(conn, cursor)


@app.route("/api/teacher/courses/<int:course_id>/students")
@teacher_required
def api_teacher_course_students(course_id):
    tid = session.get("user_id")
    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        if not teacher_owns_course(cursor, tid, course_id):
            return jsonify({"error": "Forbidden: not assigned to this course."}), 403
        cursor.execute(
            """
            SELECT s.student_id, s.full_name, s.email, s.semester, e.section
            FROM enrollments e
            INNER JOIN students s ON e.student_id = s.student_id
            WHERE e.course_id = %s
            ORDER BY s.full_name ASC
            """,
            (course_id,),
        )
        return jsonify({"course_id": course_id, "students": cursor.fetchall()})
    except mysql.connector.Error as err:
        return jsonify({"error": format_db_error(err)}), 500
    finally:
        close_db(conn, cursor)


# =============================================================================
# Admin Dashboard Route
# =============================================================================


@app.route("/dashboard")
@admin_required
def dashboard():
    stats = {
        "total_students": 0,
        "total_teachers": 0,
        "total_departments": 0,
        "total_courses": 0,
        "total_assignments": 0,
        "total_submissions": 0,
        "total_marks": 0,
        "total_mappings": 0,
    }
    attendance_summary = {
        "total": 0,
        "present": 0,
        "late": 0,
        "absent": 0,
        "rate": 0,
    }
    recent_students = []
    recent_attendance = []

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)

        cursor.execute("SELECT COUNT(*) AS count FROM students")
        stats["total_students"] = cursor.fetchone()["count"]
        cursor.execute("SELECT COUNT(*) AS count FROM teachers")
        stats["total_teachers"] = cursor.fetchone()["count"]
        cursor.execute("SELECT COUNT(*) AS count FROM departments")
        stats["total_departments"] = cursor.fetchone()["count"]
        cursor.execute("SELECT COUNT(*) AS count FROM courses")
        stats["total_courses"] = cursor.fetchone()["count"]
        cursor.execute("SELECT COUNT(*) AS count FROM assignments")
        stats["total_assignments"] = cursor.fetchone()["count"]
        cursor.execute("SELECT COUNT(*) AS count FROM assignment_submissions")
        stats["total_submissions"] = cursor.fetchone()["count"]
        cursor.execute("SELECT COUNT(*) AS count FROM marks")
        stats["total_marks"] = cursor.fetchone()["count"]
        cursor.execute("SELECT COUNT(*) AS count FROM teacher_courses")
        stats["total_mappings"] = cursor.fetchone()["count"]

        cursor.execute(
            """
            SELECT
                s.student_id, s.full_name, s.email, s.semester, s.enrollment_date,
                d.department_name, d.department_code
            FROM students s
            INNER JOIN departments d ON s.department_id = d.department_id
            ORDER BY s.enrollment_date DESC, s.student_id DESC
            LIMIT 5
            """
        )
        recent_students = cursor.fetchall()

        cursor.execute(
            """
            SELECT
                COUNT(*) AS total,
                COALESCE(SUM(CASE WHEN status = 'Present' THEN 1 ELSE 0 END), 0) AS present,
                COALESCE(SUM(CASE WHEN status = 'Late' THEN 1 ELSE 0 END), 0) AS late,
                COALESCE(SUM(CASE WHEN status = 'Absent' THEN 1 ELSE 0 END), 0) AS absent
            FROM attendance
            """
        )
        att_row = cursor.fetchone()
        total_att = int(att_row["total"] or 0)
        present_att = int(att_row["present"] or 0)
        late_att = int(att_row["late"] or 0)
        absent_att = int(att_row["absent"] or 0)
        rate = round(((present_att + late_att) / total_att) * 100, 1) if total_att > 0 else 0

        attendance_summary = {
            "total": total_att,
            "present": present_att,
            "late": late_att,
            "absent": absent_att,
            "rate": rate,
        }

        cursor.execute(
            """
            SELECT
                a.attendance_id, a.attendance_date, a.status,
                s.full_name AS student_name, c.course_code, c.course_name
            FROM attendance a
            INNER JOIN students s ON a.student_id = s.student_id
            INNER JOIN courses c ON a.course_id = c.course_id
            ORDER BY a.attendance_date DESC, a.attendance_id DESC
            LIMIT 5
            """
        )
        recent_attendance = cursor.fetchall()
    except mysql.connector.Error as err:
        flash(format_db_error(err), "error")
    finally:
        close_db(conn, cursor)

    return render_template(
        "dashboard.html",
        active_page="dashboard",
        stats=stats,
        attendance_summary=attendance_summary,
        recent_students=recent_students,
        recent_attendance=recent_attendance,
    )


# =============================================================================
# Admin: Student Management Routes
# =============================================================================


@app.route("/students")
@admin_required
def students():
    search_query = request.args.get("q", "").strip()
    student_list = []

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)

        base_sql = """
            SELECT
                s.student_id, s.full_name, s.email, s.phone, s.semester, s.enrollment_date,
                d.department_id, d.department_name, d.department_code,
                (SELECT COUNT(*) FROM enrollments e WHERE e.student_id = s.student_id) AS course_count
            FROM students s
            INNER JOIN departments d ON s.department_id = d.department_id
        """

        if search_query:
            like_pattern = f"%{search_query}%"
            if search_query.isdigit():
                cursor.execute(
                    base_sql + " WHERE s.student_id = %s OR s.full_name LIKE %s ORDER BY s.student_id DESC",
                    (int(search_query), like_pattern),
                )
            else:
                cursor.execute(
                    base_sql + " WHERE s.full_name LIKE %s OR s.email LIKE %s ORDER BY s.student_id DESC",
                    (like_pattern, like_pattern),
                )
        else:
            cursor.execute(base_sql + " ORDER BY s.student_id DESC")

        student_list = cursor.fetchall()
    except mysql.connector.Error as err:
        flash(format_db_error(err), "error")
    finally:
        close_db(conn, cursor)

    return render_template(
        "students.html",
        active_page="students",
        students=student_list,
        search_query=search_query,
    )


@app.route("/students/add", methods=["GET", "POST"])
@admin_required
def add_student():
    departments_list = []
    form_data = {
        "full_name": "",
        "email": "",
        "phone": "",
        "department_id": "",
        "semester": "",
        "enrollment_date": date.today().isoformat(),
    }

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        departments_list = fetch_all_departments(cursor)

        if request.method == "POST":
            form_data = {
                "full_name": request.form.get("full_name", "").strip(),
                "email": request.form.get("email", "").strip().lower(),
                "phone": request.form.get("phone", "").strip(),
                "department_id": request.form.get("department_id", "").strip(),
                "semester": request.form.get("semester", "").strip(),
                "enrollment_date": request.form.get("enrollment_date", "").strip(),
            }
            raw_password = request.form.get("password", "").strip() or "student123"
            auto_enroll = request.form.get("auto_enroll", "1") == "1"

            dept_id = parse_positive_int(form_data["department_id"])
            semester = parse_positive_int(form_data["semester"], min_val=1, max_val=12)

            if not form_data["full_name"] or not form_data["phone"]:
                flash("Full name and phone number are required.", "error")
            elif not is_valid_email(form_data["email"]):
                flash("Please provide a valid email address.", "error")
            elif dept_id is None:
                flash("Please select a valid department.", "error")
            elif semester is None:
                flash("Semester must be a number between 1 and 12.", "error")
            elif not is_valid_date(form_data["enrollment_date"]):
                flash("Please provide a valid enrollment date.", "error")
            elif len(raw_password) < 6:
                flash("Student password must be at least 6 characters.", "error")
            else:
                try:
                    cursor.execute(
                        """
                        INSERT INTO students
                            (full_name, email, password_hash, phone, department_id, semester, enrollment_date)
                        VALUES (%s, %s, %s, %s, %s, %s, %s)
                        """,
                        (
                            form_data["full_name"],
                            form_data["email"],
                            hash_password(raw_password),
                            form_data["phone"],
                            dept_id,
                            semester,
                            form_data["enrollment_date"],
                        ),
                    )
                    new_student_id = cursor.lastrowid
                    if auto_enroll:
                        cursor.execute(
                            "SELECT course_id FROM courses WHERE department_id = %s",
                            (dept_id,),
                        )
                        for c_row in cursor.fetchall():
                            cursor.execute(
                                "INSERT IGNORE INTO enrollments (student_id, course_id, section) VALUES (%s, %s, 'A')",
                                (new_student_id, c_row["course_id"]),
                            )
                    conn.commit()
                    flash("New student account created successfully.", "success")
                    return redirect(url_for("students"))
                except mysql.connector.IntegrityError as err:
                    conn.rollback()
                    if err.errno == 1062:
                        flash("A student with this email address already exists.", "error")
                    else:
                        flash(format_db_error(err), "error")
    except mysql.connector.Error as err:
        flash(format_db_error(err), "error")
    finally:
        close_db(conn, cursor)

    return render_template(
        "add_student.html",
        active_page="students",
        departments=departments_list,
        form_data=form_data,
    )


@app.route("/students/edit/<int:student_id>", methods=["GET", "POST"])
@admin_required
def edit_student(student_id):
    departments_list = []
    student = None

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        departments_list = fetch_all_departments(cursor)

        cursor.execute("SELECT * FROM students WHERE student_id = %s", (student_id,))
        student = cursor.fetchone()
        if not student:
            flash("Student record not found.", "error")
            return redirect(url_for("students"))

        if student["enrollment_date"]:
            student["enrollment_date"] = str(student["enrollment_date"])

        if request.method == "POST":
            full_name = request.form.get("full_name", "").strip()
            email = request.form.get("email", "").strip().lower()
            phone = request.form.get("phone", "").strip()
            dept_id_raw = request.form.get("department_id", "").strip()
            semester_raw = request.form.get("semester", "").strip()
            enrollment_date = request.form.get("enrollment_date", "").strip()
            new_password = request.form.get("password", "").strip()

            student.update(
                {
                    "full_name": full_name,
                    "email": email,
                    "phone": phone,
                    "department_id": dept_id_raw,
                    "semester": semester_raw,
                    "enrollment_date": enrollment_date,
                }
            )

            dept_id = parse_positive_int(dept_id_raw)
            semester = parse_positive_int(semester_raw, min_val=1, max_val=12)

            if not full_name or not phone:
                flash("Full name and phone number are required.", "error")
            elif not is_valid_email(email):
                flash("Please provide a valid email address.", "error")
            elif dept_id is None:
                flash("Please select a valid department.", "error")
            elif semester is None:
                flash("Semester must be a number between 1 and 12.", "error")
            elif not is_valid_date(enrollment_date):
                flash("Please provide a valid enrollment date.", "error")
            elif new_password and len(new_password) < 6:
                flash("New password must be at least 6 characters.", "error")
            else:
                try:
                    if new_password:
                        cursor.execute(
                            """
                            UPDATE students
                            SET full_name = %s, email = %s, password_hash = %s, phone = %s,
                                department_id = %s, semester = %s, enrollment_date = %s
                            WHERE student_id = %s
                            """,
                            (
                                full_name, email, hash_password(new_password),
                                phone, dept_id, semester, enrollment_date, student_id,
                            ),
                        )
                    else:
                        cursor.execute(
                            """
                            UPDATE students
                            SET full_name = %s, email = %s, phone = %s,
                                department_id = %s, semester = %s, enrollment_date = %s
                            WHERE student_id = %s
                            """,
                            (full_name, email, phone, dept_id, semester, enrollment_date, student_id),
                        )
                    conn.commit()
                    flash("Student record updated successfully.", "success")
                    return redirect(url_for("students"))
                except mysql.connector.IntegrityError as err:
                    conn.rollback()
                    if err.errno == 1062:
                        flash("Another student with this email address already exists.", "error")
                    else:
                        flash(format_db_error(err), "error")
    except mysql.connector.Error as err:
        flash(format_db_error(err), "error")
    finally:
        close_db(conn, cursor)

    return render_template(
        "edit_student.html",
        active_page="students",
        departments=departments_list,
        student=student,
    )


@app.route("/students/delete/<int:student_id>", methods=["POST"])
@admin_required
def delete_student(student_id):
    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("DELETE FROM students WHERE student_id = %s", (student_id,))
        conn.commit()
        if cursor.rowcount > 0:
            flash("Student deleted successfully.", "success")
        else:
            flash("Student record not found.", "error")
    except mysql.connector.Error as err:
        if conn:
            conn.rollback()
        flash(format_db_error(err), "error")
    finally:
        close_db(conn, cursor)

    return redirect(url_for("students"))


# =============================================================================
# Admin: Teacher Management Routes
# =============================================================================


def load_teachers_context(cursor, search_query="", edit_id=None):
    departments_list = fetch_all_departments(cursor)

    base_sql = """
        SELECT
            t.teacher_id, t.full_name, t.email, t.phone, t.specialization,
            d.department_id, d.department_name, d.department_code,
            (SELECT COUNT(DISTINCT tc.course_id) FROM teacher_courses tc WHERE tc.teacher_id = t.teacher_id) AS course_count
        FROM teachers t
        INNER JOIN departments d ON t.department_id = d.department_id
    """

    if search_query:
        like_pattern = f"%{search_query}%"
        if search_query.isdigit():
            cursor.execute(
                base_sql
                + " WHERE t.teacher_id = %s OR t.full_name LIKE %s OR t.specialization LIKE %s ORDER BY t.teacher_id DESC",
                (int(search_query), like_pattern, like_pattern),
            )
        else:
            cursor.execute(
                base_sql
                + """
                WHERE t.full_name LIKE %s OR t.email LIKE %s
                   OR t.specialization LIKE %s OR d.department_name LIKE %s
                ORDER BY t.teacher_id DESC
                """,
                (like_pattern, like_pattern, like_pattern, like_pattern),
            )
    else:
        cursor.execute(base_sql + " ORDER BY t.teacher_id DESC")

    teacher_list = cursor.fetchall()
    edit_teacher = None
    if edit_id is not None:
        cursor.execute("SELECT * FROM teachers WHERE teacher_id = %s", (edit_id,))
        edit_teacher = cursor.fetchone()

    return departments_list, teacher_list, edit_teacher


@app.route("/teachers")
@admin_required
def teachers():
    search_query = request.args.get("q", "").strip()
    departments_list = []
    teacher_list = []

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        departments_list, teacher_list, _ = load_teachers_context(cursor, search_query)
    except mysql.connector.Error as err:
        flash(format_db_error(err), "error")
    finally:
        close_db(conn, cursor)

    return render_template(
        "teachers.html",
        active_page="teachers",
        departments=departments_list,
        teachers=teacher_list,
        edit_teacher=None,
        search_query=search_query,
    )


@app.route("/teachers/add", methods=["POST"])
@admin_required
def add_teacher():
    full_name = request.form.get("full_name", "").strip()
    email = request.form.get("email", "").strip().lower()
    phone = request.form.get("phone", "").strip()
    dept_id = parse_positive_int(request.form.get("department_id"))
    specialization = request.form.get("specialization", "").strip()
    raw_password = request.form.get("password", "").strip() or "teacher123"

    if not full_name or not phone or not specialization:
        flash("Full name, phone number, and specialization are required.", "error")
        return redirect(url_for("teachers"))
    if not is_valid_email(email):
        flash("Please provide a valid teacher email address.", "error")
        return redirect(url_for("teachers"))
    if dept_id is None:
        flash("Please select a valid department.", "error")
        return redirect(url_for("teachers"))
    if len(raw_password) < 6:
        flash("Teacher password must be at least 6 characters.", "error")
        return redirect(url_for("teachers"))

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            """
            INSERT INTO teachers (full_name, email, password_hash, phone, department_id, specialization)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (full_name, email, hash_password(raw_password), phone, dept_id, specialization),
        )
        conn.commit()
        flash("Teacher account created successfully.", "success")
    except mysql.connector.IntegrityError as err:
        if conn:
            conn.rollback()
        if err.errno == 1062:
            flash("A teacher with this email address already exists.", "error")
        else:
            flash(format_db_error(err), "error")
    except mysql.connector.Error as err:
        flash(format_db_error(err), "error")
    finally:
        close_db(conn, cursor)

    return redirect(url_for("teachers"))


@app.route("/teachers/edit/<int:teacher_id>", methods=["GET", "POST"])
@admin_required
def edit_teacher(teacher_id):
    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)

        if request.method == "POST":
            full_name = request.form.get("full_name", "").strip()
            email = request.form.get("email", "").strip().lower()
            phone = request.form.get("phone", "").strip()
            dept_id = parse_positive_int(request.form.get("department_id"))
            specialization = request.form.get("specialization", "").strip()
            new_password = request.form.get("password", "").strip()

            if not full_name or not phone or not specialization:
                flash("Full name, phone number, and specialization are required.", "error")
            elif not is_valid_email(email):
                flash("Please provide a valid teacher email address.", "error")
            elif dept_id is None:
                flash("Please select a valid department.", "error")
            elif new_password and len(new_password) < 6:
                flash("New password must be at least 6 characters.", "error")
            else:
                try:
                    if new_password:
                        cursor.execute(
                            """
                            UPDATE teachers
                            SET full_name = %s, email = %s, password_hash = %s, phone = %s,
                                department_id = %s, specialization = %s
                            WHERE teacher_id = %s
                            """,
                            (full_name, email, hash_password(new_password), phone, dept_id, specialization, teacher_id),
                        )
                    else:
                        cursor.execute(
                            """
                            UPDATE teachers
                            SET full_name = %s, email = %s, phone = %s,
                                department_id = %s, specialization = %s
                            WHERE teacher_id = %s
                            """,
                            (full_name, email, phone, dept_id, specialization, teacher_id),
                        )
                    conn.commit()
                    flash("Teacher information updated successfully.", "success")
                    return redirect(url_for("teachers"))
                except mysql.connector.IntegrityError as err:
                    conn.rollback()
                    if err.errno == 1062:
                        flash("Another teacher with this email address already exists.", "error")
                    else:
                        flash(format_db_error(err), "error")

        departments_list, teacher_list, teacher_to_edit = load_teachers_context(cursor, edit_id=teacher_id)
        if not teacher_to_edit:
            flash("Teacher record not found.", "error")
            return redirect(url_for("teachers"))

        return render_template(
            "teachers.html",
            active_page="teachers",
            departments=departments_list,
            teachers=teacher_list,
            edit_teacher=teacher_to_edit,
            search_query="",
        )
    except mysql.connector.Error as err:
        flash(format_db_error(err), "error")
        return redirect(url_for("teachers"))
    finally:
        close_db(conn, cursor)


@app.route("/teachers/delete/<int:teacher_id>", methods=["POST"])
@admin_required
def delete_teacher(teacher_id):
    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("DELETE FROM teachers WHERE teacher_id = %s", (teacher_id,))
        conn.commit()
        if cursor.rowcount > 0:
            flash("Teacher deleted successfully.", "success")
        else:
            flash("Teacher record not found.", "error")
    except mysql.connector.Error as err:
        if conn:
            conn.rollback()
        flash(format_db_error(err), "error")
    finally:
        close_db(conn, cursor)

    return redirect(url_for("teachers"))


# =============================================================================
# Admin: Department Management Routes
# =============================================================================


@app.route("/departments")
@admin_required
def departments():
    department_list = []
    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        department_list = fetch_all_departments(cursor)
    except mysql.connector.Error as err:
        flash(format_db_error(err), "error")
    finally:
        close_db(conn, cursor)

    return render_template(
        "departments.html",
        active_page="departments",
        departments=department_list,
        edit_department=None,
    )


@app.route("/departments/add", methods=["POST"])
@admin_required
def add_department():
    department_name = request.form.get("department_name", "").strip()
    department_code = request.form.get("department_code", "").strip().upper()
    head_of_department = request.form.get("head_of_department", "").strip()

    if not department_name or not department_code or not head_of_department:
        flash("All department fields are required.", "error")
        return redirect(url_for("departments"))

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            """
            INSERT INTO departments (department_name, department_code, head_of_department)
            VALUES (%s, %s, %s)
            """,
            (department_name, department_code, head_of_department),
        )
        conn.commit()
        flash("Department added successfully.", "success")
    except mysql.connector.IntegrityError as err:
        if conn:
            conn.rollback()
        if err.errno == 1062:
            flash("A department with this name or code already exists.", "error")
        else:
            flash(format_db_error(err), "error")
    except mysql.connector.Error as err:
        flash(format_db_error(err), "error")
    finally:
        close_db(conn, cursor)

    return redirect(url_for("departments"))


@app.route("/departments/edit/<int:department_id>", methods=["GET", "POST"])
@admin_required
def edit_department(department_id):
    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)

        if request.method == "POST":
            department_name = request.form.get("department_name", "").strip()
            department_code = request.form.get("department_code", "").strip().upper()
            head_of_department = request.form.get("head_of_department", "").strip()

            if not department_name or not department_code or not head_of_department:
                flash("All department fields are required.", "error")
            else:
                try:
                    cursor.execute(
                        """
                        UPDATE departments
                        SET department_name = %s, department_code = %s, head_of_department = %s
                        WHERE department_id = %s
                        """,
                        (department_name, department_code, head_of_department, department_id),
                    )
                    conn.commit()
                    flash("Department updated successfully.", "success")
                    return redirect(url_for("departments"))
                except mysql.connector.IntegrityError as err:
                    conn.rollback()
                    if err.errno == 1062:
                        flash("Another department already uses this name or code.", "error")
                    else:
                        flash(format_db_error(err), "error")

        department_list = fetch_all_departments(cursor)
        cursor.execute("SELECT * FROM departments WHERE department_id = %s", (department_id,))
        dept_to_edit = cursor.fetchone()
        if not dept_to_edit:
            flash("Department not found.", "error")
            return redirect(url_for("departments"))

        return render_template(
            "departments.html",
            active_page="departments",
            departments=department_list,
            edit_department=dept_to_edit,
        )
    except mysql.connector.Error as err:
        flash(format_db_error(err), "error")
        return redirect(url_for("departments"))
    finally:
        close_db(conn, cursor)


@app.route("/departments/delete/<int:department_id>", methods=["POST"])
@admin_required
def delete_department(department_id):
    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("DELETE FROM departments WHERE department_id = %s", (department_id,))
        conn.commit()
        if cursor.rowcount > 0:
            flash("Department deleted successfully.", "success")
        else:
            flash("Department not found.", "error")
    except mysql.connector.IntegrityError:
        if conn:
            conn.rollback()
        flash("Cannot delete this department because students, teachers, or courses are assigned to it.", "error")
    except mysql.connector.Error as err:
        if conn:
            conn.rollback()
        flash(format_db_error(err), "error")
    finally:
        close_db(conn, cursor)

    return redirect(url_for("departments"))


# =============================================================================
# Admin: Course Management Routes
# =============================================================================


def load_courses_context(cursor, search_query="", edit_id=None):
    departments_list = fetch_all_departments(cursor)

    base_sql = """
        SELECT
            c.course_id, c.course_name, c.course_code, c.credit_hours,
            d.department_id, d.department_name, d.department_code,
            (SELECT GROUP_CONCAT(DISTINCT t.full_name ORDER BY t.full_name SEPARATOR ', ')
             FROM teacher_courses tc INNER JOIN teachers t ON tc.teacher_id = t.teacher_id
             WHERE tc.course_id = c.course_id) AS assigned_teachers,
            (SELECT COUNT(*) FROM enrollments e WHERE e.course_id = c.course_id) AS enrolled_count
        FROM courses c
        INNER JOIN departments d ON c.department_id = d.department_id
    """

    if search_query:
        like_pattern = f"%{search_query}%"
        if search_query.isdigit():
            cursor.execute(
                base_sql
                + " WHERE c.course_id = %s OR c.course_name LIKE %s OR c.course_code LIKE %s ORDER BY c.course_id DESC",
                (int(search_query), like_pattern, like_pattern),
            )
        else:
            cursor.execute(
                base_sql
                + " WHERE c.course_name LIKE %s OR c.course_code LIKE %s OR d.department_name LIKE %s ORDER BY c.course_id DESC",
                (like_pattern, like_pattern, like_pattern),
            )
    else:
        cursor.execute(base_sql + " ORDER BY c.course_id DESC")

    course_list = cursor.fetchall()
    edit_course = None
    if edit_id is not None:
        cursor.execute("SELECT * FROM courses WHERE course_id = %s", (edit_id,))
        edit_course = cursor.fetchone()

    return departments_list, course_list, edit_course


@app.route("/courses")
@admin_required
def courses():
    search_query = request.args.get("q", "").strip()
    departments_list = []
    course_list = []

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        departments_list, course_list, _ = load_courses_context(cursor, search_query)
    except mysql.connector.Error as err:
        flash(format_db_error(err), "error")
    finally:
        close_db(conn, cursor)

    return render_template(
        "courses.html",
        active_page="courses",
        departments=departments_list,
        courses=course_list,
        edit_course=None,
        search_query=search_query,
    )


@app.route("/courses/add", methods=["POST"])
@admin_required
def add_course():
    course_name = request.form.get("course_name", "").strip()
    course_code = request.form.get("course_code", "").strip().upper()
    credit_hours = parse_positive_int(request.form.get("credit_hours"), min_val=1, max_val=6)
    dept_id = parse_positive_int(request.form.get("department_id"))

    if not course_name or not course_code:
        flash("Course name and course code are required.", "error")
        return redirect(url_for("courses"))
    if credit_hours is None:
        flash("Credit hours must be a whole number between 1 and 6.", "error")
        return redirect(url_for("courses"))
    if dept_id is None:
        flash("Please select a valid department.", "error")
        return redirect(url_for("courses"))

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            """
            INSERT INTO courses (course_name, course_code, credit_hours, department_id)
            VALUES (%s, %s, %s, %s)
            """,
            (course_name, course_code, credit_hours, dept_id),
        )
        conn.commit()
        flash("Course added successfully.", "success")
    except mysql.connector.IntegrityError as err:
        if conn:
            conn.rollback()
        if err.errno == 1062:
            flash("A course with this course code already exists.", "error")
        else:
            flash(format_db_error(err), "error")
    except mysql.connector.Error as err:
        flash(format_db_error(err), "error")
    finally:
        close_db(conn, cursor)

    return redirect(url_for("courses"))


@app.route("/courses/edit/<int:course_id>", methods=["GET", "POST"])
@admin_required
def edit_course(course_id):
    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)

        if request.method == "POST":
            course_name = request.form.get("course_name", "").strip()
            course_code = request.form.get("course_code", "").strip().upper()
            credit_hours = parse_positive_int(request.form.get("credit_hours"), min_val=1, max_val=6)
            dept_id = parse_positive_int(request.form.get("department_id"))

            if not course_name or not course_code:
                flash("Course name and course code are required.", "error")
            elif credit_hours is None:
                flash("Credit hours must be a whole number between 1 and 6.", "error")
            elif dept_id is None:
                flash("Please select a valid department.", "error")
            else:
                try:
                    cursor.execute(
                        """
                        UPDATE courses
                        SET course_name = %s, course_code = %s, credit_hours = %s, department_id = %s
                        WHERE course_id = %s
                        """,
                        (course_name, course_code, credit_hours, dept_id, course_id),
                    )
                    conn.commit()
                    flash("Course updated successfully.", "success")
                    return redirect(url_for("courses"))
                except mysql.connector.IntegrityError as err:
                    conn.rollback()
                    if err.errno == 1062:
                        flash("Another course already uses this course code.", "error")
                    else:
                        flash(format_db_error(err), "error")

        departments_list, course_list, course_to_edit = load_courses_context(cursor, edit_id=course_id)
        if not course_to_edit:
            flash("Course record not found.", "error")
            return redirect(url_for("courses"))

        return render_template(
            "courses.html",
            active_page="courses",
            departments=departments_list,
            courses=course_list,
            edit_course=course_to_edit,
            search_query="",
        )
    except mysql.connector.Error as err:
        flash(format_db_error(err), "error")
        return redirect(url_for("courses"))
    finally:
        close_db(conn, cursor)


@app.route("/courses/delete/<int:course_id>", methods=["POST"])
@admin_required
def delete_course(course_id):
    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("DELETE FROM courses WHERE course_id = %s", (course_id,))
        conn.commit()
        if cursor.rowcount > 0:
            flash("Course deleted successfully.", "success")
        else:
            flash("Course record not found.", "error")
    except mysql.connector.Error as err:
        if conn:
            conn.rollback()
        flash(format_db_error(err), "error")
    finally:
        close_db(conn, cursor)

    return redirect(url_for("courses"))


# =============================================================================
# Admin: Assign Courses/Classes to Teachers & Enroll Students
# =============================================================================


@app.route("/admin/assignments-map")
@admin_required
def admin_assignments_map():
    teachers_list = []
    students_list = []
    courses_list = []
    departments_list = []
    teacher_mappings = []
    student_enrollments = []

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)

        departments_list = fetch_all_departments(cursor)

        cursor.execute(
            """
            SELECT t.teacher_id, t.full_name, d.department_code
            FROM teachers t INNER JOIN departments d ON t.department_id = d.department_id
            ORDER BY t.full_name ASC
            """
        )
        teachers_list = cursor.fetchall()

        cursor.execute(
            """
            SELECT s.student_id, s.full_name, d.department_code, s.semester
            FROM students s INNER JOIN departments d ON s.department_id = d.department_id
            ORDER BY s.full_name ASC
            """
        )
        students_list = cursor.fetchall()

        cursor.execute(
            """
            SELECT c.course_id, c.course_code, c.course_name, d.department_id, d.department_code
            FROM courses c INNER JOIN departments d ON c.department_id = d.department_id
            ORDER BY c.course_code ASC
            """
        )
        courses_list = cursor.fetchall()

        cursor.execute(
            """
            SELECT tc.assignment_map_id, tc.section, tc.academic_term, tc.assigned_at,
                   t.teacher_id, t.full_name AS teacher_name,
                   c.course_id, c.course_code, c.course_name, d.department_code
            FROM teacher_courses tc
            INNER JOIN teachers t ON tc.teacher_id = t.teacher_id
            INNER JOIN courses c ON tc.course_id = c.course_id
            INNER JOIN departments d ON c.department_id = d.department_id
            ORDER BY c.course_code ASC, tc.section ASC, t.full_name ASC
            """
        )
        teacher_mappings = cursor.fetchall()

        cursor.execute(
            """
            SELECT e.enrollment_id, e.section, e.enrolled_at,
                   s.student_id, s.full_name AS student_name, s.semester,
                   c.course_id, c.course_code, c.course_name, d.department_code
            FROM enrollments e
            INNER JOIN students s ON e.student_id = s.student_id
            INNER JOIN courses c ON e.course_id = c.course_id
            INNER JOIN departments d ON c.department_id = d.department_id
            ORDER BY c.course_code ASC, s.full_name ASC
            """
        )
        student_enrollments = cursor.fetchall()
    except mysql.connector.Error as err:
        flash(format_db_error(err), "error")
    finally:
        close_db(conn, cursor)

    return render_template(
        "admin_assignments_map.html",
        active_page="assignments_map",
        teachers=teachers_list,
        students=students_list,
        courses=courses_list,
        departments=departments_list,
        teacher_mappings=teacher_mappings,
        student_enrollments=student_enrollments,
    )


@app.route("/admin/teacher-courses/assign", methods=["POST"])
@admin_required
def assign_teacher_course():
    teacher_id = parse_positive_int(request.form.get("teacher_id"))
    course_id = parse_positive_int(request.form.get("course_id"))
    section = (request.form.get("section", "A").strip().upper() or "A")[:20]
    academic_term = (request.form.get("academic_term", "Fall 2026").strip() or "Fall 2026")[:30]

    if not teacher_id or not course_id:
        flash("Please select both a teacher and a course.", "error")
        return redirect(url_for("admin_assignments_map"))

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            """
            INSERT INTO teacher_courses (teacher_id, course_id, section, academic_term)
            VALUES (%s, %s, %s, %s)
            ON DUPLICATE KEY UPDATE academic_term = VALUES(academic_term)
            """,
            (teacher_id, course_id, section, academic_term),
        )
        conn.commit()
        flash("Subject/class assigned to teacher successfully.", "success")
    except mysql.connector.Error as err:
        if conn:
            conn.rollback()
        flash(format_db_error(err), "error")
    finally:
        close_db(conn, cursor)
    return redirect(url_for("admin_assignments_map"))


@app.route("/admin/teacher-courses/delete/<int:mapping_id>", methods=["POST"])
@admin_required
def delete_teacher_course(mapping_id):
    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("DELETE FROM teacher_courses WHERE assignment_map_id = %s", (mapping_id,))
        conn.commit()
        flash("Teacher course assignment removed.", "success")
    except mysql.connector.Error as err:
        if conn:
            conn.rollback()
        flash(format_db_error(err), "error")
    finally:
        close_db(conn, cursor)
    return redirect(url_for("admin_assignments_map"))


@app.route("/admin/enrollments/add", methods=["POST"])
@admin_required
def add_enrollment():
    student_id = parse_positive_int(request.form.get("student_id"))
    course_id = parse_positive_int(request.form.get("course_id"))
    section = (request.form.get("section", "A").strip().upper() or "A")[:20]

    if not student_id or not course_id:
        flash("Please select both a student and a course.", "error")
        return redirect(url_for("admin_assignments_map"))

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            """
            INSERT INTO enrollments (student_id, course_id, section)
            VALUES (%s, %s, %s)
            ON DUPLICATE KEY UPDATE section = VALUES(section)
            """,
            (student_id, course_id, section),
        )
        conn.commit()
        flash("Student enrolled in course successfully.", "success")
    except mysql.connector.Error as err:
        if conn:
            conn.rollback()
        flash(format_db_error(err), "error")
    finally:
        close_db(conn, cursor)
    return redirect(url_for("admin_assignments_map"))


@app.route("/admin/enrollments/bulk-dept", methods=["POST"])
@admin_required
def bulk_enroll_department():
    department_id = parse_positive_int(request.form.get("department_id"))
    course_id = parse_positive_int(request.form.get("course_id"))
    section = (request.form.get("section", "A").strip().upper() or "A")[:20]

    if not department_id or not course_id:
        flash("Please select both a department and a course.", "error")
        return redirect(url_for("admin_assignments_map"))

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT student_id FROM students WHERE department_id = %s", (department_id,))
        student_ids = [row[0] for row in cursor.fetchall()]
        added = 0
        for sid in student_ids:
            cursor.execute(
                "INSERT IGNORE INTO enrollments (student_id, course_id, section) VALUES (%s, %s, %s)",
                (sid, course_id, section),
            )
            added += cursor.rowcount
        conn.commit()
        flash(f"Enrolled {added} new student(s) from the selected department.", "success")
    except mysql.connector.Error as err:
        if conn:
            conn.rollback()
        flash(format_db_error(err), "error")
    finally:
        close_db(conn, cursor)
    return redirect(url_for("admin_assignments_map"))


@app.route("/admin/enrollments/delete/<int:enrollment_id>", methods=["POST"])
@admin_required
def delete_enrollment(enrollment_id):
    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("DELETE FROM enrollments WHERE enrollment_id = %s", (enrollment_id,))
        conn.commit()
        flash("Student enrollment removed.", "success")
    except mysql.connector.Error as err:
        if conn:
            conn.rollback()
        flash(format_db_error(err), "error")
    finally:
        close_db(conn, cursor)
    return redirect(url_for("admin_assignments_map"))


# =============================================================================
# Admin: Attendance Management Routes (Enhanced with Late & Update)
# =============================================================================


@app.route("/attendance")
@admin_required
def attendance():
    students_list = []
    courses_list = []
    attendance_records = []

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)

        cursor.execute(
            """
            SELECT s.student_id, s.full_name, d.department_code
            FROM students s INNER JOIN departments d ON s.department_id = d.department_id
            ORDER BY s.full_name ASC
            """
        )
        students_list = cursor.fetchall()

        cursor.execute("SELECT course_id, course_code, course_name FROM courses ORDER BY course_code ASC")
        courses_list = cursor.fetchall()

        cursor.execute(
            """
            SELECT
                a.attendance_id, a.attendance_date, a.status,
                s.student_id, s.full_name AS student_name,
                c.course_code, c.course_name,
                t.full_name AS teacher_name
            FROM attendance a
            INNER JOIN students s ON a.student_id = s.student_id
            INNER JOIN courses c ON a.course_id = c.course_id
            LEFT JOIN teachers t ON a.marked_by_teacher_id = t.teacher_id
            ORDER BY a.attendance_date DESC, a.attendance_id DESC
            """
        )
        attendance_records = cursor.fetchall()
    except mysql.connector.Error as err:
        flash(format_db_error(err), "error")
    finally:
        close_db(conn, cursor)

    return render_template(
        "attendance.html",
        active_page="attendance",
        students=students_list,
        courses=courses_list,
        records=attendance_records,
        today_date=date.today().isoformat(),
    )


@app.route("/attendance/mark", methods=["POST"])
@admin_required
def mark_attendance():
    student_id = parse_positive_int(request.form.get("student_id"))
    course_id = parse_positive_int(request.form.get("course_id"))
    attendance_date = request.form.get("attendance_date", "").strip()
    status = request.form.get("status", "").strip()

    if student_id is None or course_id is None:
        flash("Please select both a student and a course.", "error")
        return redirect(url_for("attendance"))
    if not is_valid_date(attendance_date):
        flash("Please select a valid attendance date.", "error")
        return redirect(url_for("attendance"))
    if status not in VALID_ATTENDANCE_STATUSES:
        flash("Attendance status must be Present, Absent, or Late.", "error")
        return redirect(url_for("attendance"))

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            """
            INSERT INTO attendance (student_id, course_id, attendance_date, status)
            VALUES (%s, %s, %s, %s)
            ON DUPLICATE KEY UPDATE status = VALUES(status)
            """,
            (student_id, course_id, attendance_date, status),
        )
        conn.commit()
        flash("Attendance saved successfully.", "success")
    except mysql.connector.Error as err:
        if conn:
            conn.rollback()
        flash(format_db_error(err), "error")
    finally:
        close_db(conn, cursor)

    return redirect(url_for("attendance"))


@app.route("/attendance/update/<int:attendance_id>", methods=["POST"])
@admin_required
def update_attendance(attendance_id):
    status = request.form.get("status", "").strip()
    if status not in VALID_ATTENDANCE_STATUSES:
        flash("Invalid attendance status.", "error")
        return redirect(url_for("attendance"))

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("UPDATE attendance SET status = %s WHERE attendance_id = %s", (status, attendance_id))
        conn.commit()
        flash("Attendance status updated.", "success")
    except mysql.connector.Error as err:
        if conn:
            conn.rollback()
        flash(format_db_error(err), "error")
    finally:
        close_db(conn, cursor)

    return redirect(url_for("attendance"))


@app.route("/attendance/delete/<int:attendance_id>", methods=["POST"])
@admin_required
def delete_attendance(attendance_id):
    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("DELETE FROM attendance WHERE attendance_id = %s", (attendance_id,))
        conn.commit()
        if cursor.rowcount > 0:
            flash("Attendance record deleted successfully.", "success")
        else:
            flash("Attendance record not found.", "error")
    except mysql.connector.Error as err:
        if conn:
            conn.rollback()
        flash(format_db_error(err), "error")
    finally:
        close_db(conn, cursor)

    return redirect(url_for("attendance"))


# =============================================================================
# Admin: Overall Assignments & Marks Monitoring
# =============================================================================


@app.route("/admin/overview/assignments")
@admin_required
def admin_assignments_overview():
    assignments = []
    submissions = []
    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute(
            """
            SELECT a.assignment_id, a.title, a.due_date, a.max_marks, a.attachment_name,
                   c.course_code, c.course_name, t.full_name AS teacher_name,
                   (SELECT COUNT(*) FROM enrollments e WHERE e.course_id = a.course_id) AS enrolled_count,
                   (SELECT COUNT(*) FROM assignment_submissions s WHERE s.assignment_id = a.assignment_id) AS submitted_count,
                   (SELECT COUNT(*) FROM assignment_submissions s WHERE s.assignment_id = a.assignment_id AND s.status = 'Graded') AS graded_count
            FROM assignments a
            INNER JOIN courses c ON a.course_id = c.course_id
            INNER JOIN teachers t ON a.teacher_id = t.teacher_id
            ORDER BY a.due_date DESC
            """
        )
        assignments = cursor.fetchall()

        cursor.execute(
            """
            SELECT sub.submission_id, sub.status, sub.submitted_at, sub.obtained_marks,
                   sub.feedback, sub.file_name,
                   a.title AS assignment_title, a.max_marks,
                   c.course_code, st.full_name AS student_name, t.full_name AS teacher_name
            FROM assignment_submissions sub
            INNER JOIN assignments a ON sub.assignment_id = a.assignment_id
            INNER JOIN courses c ON a.course_id = c.course_id
            INNER JOIN students st ON sub.student_id = st.student_id
            INNER JOIN teachers t ON a.teacher_id = t.teacher_id
            ORDER BY sub.submitted_at DESC
            LIMIT 50
            """
        )
        submissions = cursor.fetchall()
    except mysql.connector.Error as err:
        flash(format_db_error(err), "error")
    finally:
        close_db(conn, cursor)

    return render_template(
        "admin_overview_assignments.html",
        active_page="overview_assignments",
        assignments=assignments,
        submissions=submissions,
    )


@app.route("/admin/overview/marks")
@admin_required
def admin_marks_overview():
    marks_list = []
    course_averages = []
    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute(
            """
            SELECT m.*, s.full_name AS student_name, c.course_code, c.course_name,
                   t.full_name AS teacher_name
            FROM marks m
            INNER JOIN students s ON m.student_id = s.student_id
            INNER JOIN courses c ON m.course_id = c.course_id
            INNER JOIN teachers t ON m.teacher_id = t.teacher_id
            ORDER BY m.assessed_date DESC, m.mark_id DESC
            """
        )
        marks_list = cursor.fetchall()
        for m in marks_list:
            pct = round((float(m["obtained_marks"]) / float(m["total_marks"])) * 100, 1) if float(m["total_marks"]) > 0 else 0
            m["percentage"] = pct
            m["letter_grade"], _ = compute_letter_grade(pct)

        cursor.execute(
            """
            SELECT c.course_code, c.course_name, COUNT(m.mark_id) AS entry_count,
                   SUM(m.obtained_marks) AS sum_obtained, SUM(m.total_marks) AS sum_total
            FROM courses c
            LEFT JOIN marks m ON m.course_id = c.course_id
            GROUP BY c.course_id, c.course_code, c.course_name
            ORDER BY c.course_code ASC
            """
        )
        course_averages = cursor.fetchall()
        for row in course_averages:
            if row["sum_total"] and float(row["sum_total"]) > 0:
                row["avg_percentage"] = round((float(row["sum_obtained"]) / float(row["sum_total"])) * 100, 1)
                row["grade"], _ = compute_letter_grade(row["avg_percentage"])
            else:
                row["avg_percentage"] = None
                row["grade"] = "N/A"
    except mysql.connector.Error as err:
        flash(format_db_error(err), "error")
    finally:
        close_db(conn, cursor)

    return render_template(
        "admin_overview_marks.html",
        active_page="overview_marks",
        marks=marks_list,
        course_averages=course_averages,
    )


# =============================================================================
# Error Handlers
# =============================================================================


@app.errorhandler(403)
def forbidden(error):
    if request.path.startswith("/api/"):
        return jsonify({"error": "Forbidden."}), 403
    role = current_role()
    flash("Access denied. You do not have permission for that page.", "error")
    return redirect(url_for(home_endpoint_for_role(role)))


@app.errorhandler(404)
def page_not_found(error):
    if request.path.startswith("/api/"):
        return jsonify({"error": "Not found."}), 404
    role = current_role()
    if role:
        flash("The requested page was not found.", "error")
        return redirect(url_for(home_endpoint_for_role(role)))
    return redirect(url_for("login"))


@app.errorhandler(413)
def request_entity_too_large(error):
    flash("Uploaded file is too large. Maximum allowed size is 5 MB.", "error")
    return redirect(request.referrer or url_for("index"))


if __name__ == "__main__":
    host = os.environ.get("FLASK_HOST", "0.0.0.0")
    port = int(os.environ.get("PORT", 5000))
    app.run(host=host, port=port, debug=Config.DEBUG)
