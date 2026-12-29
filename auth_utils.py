from datetime import datetime
from functools import wraps
import re

from flask import flash, jsonify, redirect, request, session, url_for
from werkzeug.security import generate_password_hash
from werkzeug.utils import secure_filename

from config import Config

EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
VALID_ATTENDANCE_STATUSES = ("Present", "Absent", "Late")
VALID_ASSESSMENT_TYPES = ("Quiz", "Assignment", "Midterm", "Final")


def hash_password(raw_password):
    """Hash passwords with portable PBKDF2-SHA256."""
    return generate_password_hash(raw_password, method="pbkdf2:sha256:600000")


def is_valid_email(email):
    return bool(EMAIL_PATTERN.match((email or "").strip()))


def parse_positive_int(value, min_val=1, max_val=None):
    """Parse an integer within optional bounds, returning None if invalid."""
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return None
    if parsed < min_val:
        return None
    if max_val is not None and parsed > max_val:
        return None
    return parsed


def parse_float_range(value, min_val=0.0, max_val=None):
    """Parse a float within optional bounds, returning None if invalid."""
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    if parsed < min_val:
        return None
    if max_val is not None and parsed > max_val:
        return None
    return round(parsed, 2)


def is_valid_date(date_text):
    try:
        datetime.strptime(date_text, "%Y-%m-%d")
        return True
    except (TypeError, ValueError):
        return False


def parse_datetime_local(dt_text):
    """Parse HTML datetime-local or standard SQL datetime strings."""
    if not dt_text:
        return None
    cleaned = dt_text.strip().replace("T", " ")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            parsed = datetime.strptime(cleaned, fmt)
            if fmt == "%Y-%m-%d":
                parsed = parsed.replace(hour=23, minute=59, second=0)
            return parsed
        except ValueError:
            continue
    return None


def close_db(conn, cursor):
    if cursor is not None:
        cursor.close()
    if conn is not None and conn.is_connected():
        conn.close()


def format_db_error(err):
    msg = getattr(err, "msg", str(err))
    return f"Database error: {msg}. Please verify your MySQL connection and settings."


def is_safe_url(url_value):
    if not url_value:
        return True
    lowered = url_value.strip().lower()
    return lowered.startswith("http://") or lowered.startswith("https://")


def read_optional_upload(file_storage):
    """Validate and read an optional uploaded file into memory for DB storage.

    Returns (filename, mime_type, bytes_data, error_message).
    """
    if not file_storage or not file_storage.filename:
        return None, None, None, None

    raw_name = file_storage.filename.strip()
    safe_name = secure_filename(raw_name)
    if not safe_name or "." not in safe_name:
        return None, None, None, "Uploaded file must have a valid filename and extension."

    ext = safe_name.rsplit(".", 1)[1].lower()
    if ext not in Config.ALLOWED_UPLOAD_EXTENSIONS:
        allowed = ", ".join(sorted(Config.ALLOWED_UPLOAD_EXTENSIONS))
        return None, None, None, f"Unsupported file type '.{ext}'. Allowed: {allowed}."

    data = file_storage.read()
    if not data:
        return None, None, None, "Uploaded file is empty."
    if len(data) > Config.MAX_CONTENT_LENGTH:
        limit_mb = Config.MAX_CONTENT_LENGTH // (1024 * 1024)
        return None, None, None, f"File exceeds the {limit_mb} MB upload limit."

    mime_type = (file_storage.mimetype or "application/octet-stream")[:120]
    return safe_name[:255], mime_type, data, None


def compute_letter_grade(percentage):
    """Convert numeric percentage to standard university letter grade & GPA points."""
    if percentage is None:
        return "N/A", 0.0
    if percentage >= 85:
        return "A", 4.0
    if percentage >= 80:
        return "A-", 3.7
    if percentage >= 75:
        return "B+", 3.3
    if percentage >= 70:
        return "B", 3.0
    if percentage >= 65:
        return "B-", 2.7
    if percentage >= 60:
        return "C+", 2.3
    if percentage >= 55:
        return "C", 2.0
    if percentage >= 50:
        return "D", 1.0
    return "F", 0.0


def current_role():
    role = session.get("role")
    if role in ("admin", "teacher", "student"):
        return role
    if "admin_id" in session:
        return "admin"
    return None


def home_endpoint_for_role(role=None):
    role = role or current_role()
    if role == "admin":
        return "dashboard"
    if role == "teacher":
        return "teacher.dashboard"
    if role == "student":
        return "student.dashboard"
    return "login"


def _is_api_request():
    return request.path.startswith("/api/")


def roles_required(*allowed_roles):
    """Strict RBAC decorator protecting views and API endpoints by user role."""

    def decorator(view_func):
        @wraps(view_func)
        def wrapped_view(*args, **kwargs):
            role = current_role()
            if not role:
                if _is_api_request():
                    return jsonify({"error": "Authentication required."}), 401
                flash("Please sign in to access that page.", "error")
                return redirect(url_for("login"))

            if role not in allowed_roles:
                if _is_api_request():
                    return jsonify({"error": "Forbidden: insufficient role permissions."}), 403
                flash(
                    "Access denied. You do not have permission to view that section.",
                    "error",
                )
                return redirect(url_for(home_endpoint_for_role(role)))

            return view_func(*args, **kwargs)

        return wrapped_view

    return decorator


def admin_required(view_func):
    return roles_required("admin")(view_func)


def teacher_required(view_func):
    return roles_required("teacher")(view_func)


def student_required(view_func):
    return roles_required("student")(view_func)


def teacher_owns_course(cursor, teacher_id, course_id):
    cursor.execute(
        """
        SELECT 1 FROM teacher_courses
        WHERE teacher_id = %s AND course_id = %s
        LIMIT 1
        """,
        (teacher_id, course_id),
    )
    return cursor.fetchone() is not None


def teacher_can_access_student(cursor, teacher_id, student_id):
    cursor.execute(
        """
        SELECT 1
        FROM enrollments e
        INNER JOIN teacher_courses tc ON e.course_id = tc.course_id
        WHERE tc.teacher_id = %s AND e.student_id = %s
        LIMIT 1
        """,
        (teacher_id, student_id),
    )
    return cursor.fetchone() is not None


def student_enrolled_in_course(cursor, student_id, course_id):
    cursor.execute(
        """
        SELECT 1 FROM enrollments
        WHERE student_id = %s AND course_id = %s
        LIMIT 1
        """,
        (student_id, course_id),
    )
    return cursor.fetchone() is not None


def teacher_assigned_courses(cursor, teacher_id):
    """Fetch distinct courses assigned to a teacher with summary stats."""
    cursor.execute(
        """
        SELECT
            c.course_id,
            c.course_name,
            c.course_code,
            c.credit_hours,
            d.department_name,
            d.department_code,
            GROUP_CONCAT(DISTINCT tc.section ORDER BY tc.section SEPARATOR ', ') AS sections,
            MAX(tc.academic_term) AS academic_term,
            (SELECT COUNT(*) FROM enrollments e WHERE e.course_id = c.course_id) AS student_count,
            (SELECT COUNT(*) FROM assignments a WHERE a.course_id = c.course_id AND a.teacher_id = %s) AS assignment_count
        FROM teacher_courses tc
        INNER JOIN courses c ON tc.course_id = c.course_id
        INNER JOIN departments d ON c.department_id = d.department_id
        WHERE tc.teacher_id = %s
        GROUP BY c.course_id, c.course_name, c.course_code, c.credit_hours,
                 d.department_name, d.department_code
        ORDER BY c.course_code ASC
        """,
        (teacher_id, teacher_id),
    )
    return cursor.fetchall()
