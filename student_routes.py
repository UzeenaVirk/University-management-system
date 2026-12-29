from datetime import datetime

import mysql.connector
from flask import Blueprint, flash, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash

from auth_utils import (
    close_db,
    compute_letter_grade,
    format_db_error,
    hash_password,
    is_safe_url,
    read_optional_upload,
    student_enrolled_in_course,
    student_required,
)
from db import get_db_connection

student_bp = Blueprint("student", __name__, url_prefix="/student")


def _student_id():
    return session.get("user_id")


@student_bp.route("/dashboard")
@student_required
def dashboard():
    sid = _student_id()
    stats = {
        "enrolled_courses": 0,
        "attendance_rate": 0,
        "pending_assignments": 0,
        "overall_average": None,
        "overall_grade": "N/A",
    }
    courses = []
    upcoming_assignments = []
    recent_marks = []
    recent_feedback = []

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)

        cursor.execute(
            """
            SELECT
                c.course_id, c.course_code, c.course_name, c.credit_hours, e.section,
                GROUP_CONCAT(DISTINCT t.full_name ORDER BY t.full_name SEPARATOR ', ') AS teachers,
                (SELECT COUNT(*) FROM attendance a WHERE a.student_id = %s AND a.course_id = c.course_id) AS att_total,
                (SELECT COUNT(*) FROM attendance a WHERE a.student_id = %s AND a.course_id = c.course_id AND a.status IN ('Present', 'Late')) AS att_present
            FROM enrollments e
            INNER JOIN courses c ON e.course_id = c.course_id
            LEFT JOIN teacher_courses tc ON tc.course_id = c.course_id
            LEFT JOIN teachers t ON tc.teacher_id = t.teacher_id
            WHERE e.student_id = %s
            GROUP BY c.course_id, c.course_code, c.course_name, c.credit_hours, e.section
            ORDER BY c.course_code ASC
            """,
            (sid, sid, sid),
        )
        courses = cursor.fetchall()
        stats["enrolled_courses"] = len(courses)
        for c in courses:
            c["att_rate"] = (
                round((c["att_present"] / c["att_total"]) * 100, 1)
                if c["att_total"] > 0
                else 0
            )

        cursor.execute(
            """
            SELECT
                COUNT(*) AS total,
                COALESCE(SUM(CASE WHEN status IN ('Present', 'Late') THEN 1 ELSE 0 END), 0) AS attended
            FROM attendance
            WHERE student_id = %s
            """,
            (sid,),
        )
        att_row = cursor.fetchone()
        total_att = int(att_row["total"] or 0)
        attended = int(att_row["attended"] or 0)
        stats["attendance_rate"] = round((attended / total_att) * 100, 1) if total_att > 0 else 0

        cursor.execute(
            """
            SELECT
                a.assignment_id, a.title, a.due_date, a.max_marks, c.course_code,
                sub.submission_id, sub.status, sub.obtained_marks
            FROM assignments a
            INNER JOIN enrollments e ON a.course_id = e.course_id AND e.student_id = %s
            INNER JOIN courses c ON a.course_id = c.course_id
            LEFT JOIN assignment_submissions sub
                ON sub.assignment_id = a.assignment_id AND sub.student_id = %s
            ORDER BY a.due_date ASC
            """,
            (sid, sid),
        )
        all_assignments = cursor.fetchall()
        now = datetime.now()
        pending = 0
        for item in all_assignments:
            if item["submission_id"]:
                item["display_status"] = item["status"]
            elif item["due_date"] and item["due_date"] < now:
                item["display_status"] = "Missed"
            else:
                item["display_status"] = "Pending"
                pending += 1
        stats["pending_assignments"] = pending
        upcoming_assignments = all_assignments[:5]

        cursor.execute(
            """
            SELECT m.obtained_marks, m.total_marks, m.assessment_type, m.assessment_title,
                   m.remarks, m.assessed_date, c.course_code, t.full_name AS teacher_name
            FROM marks m
            INNER JOIN courses c ON m.course_id = c.course_id
            INNER JOIN teachers t ON m.teacher_id = t.teacher_id
            WHERE m.student_id = %s
            ORDER BY m.assessed_date DESC, m.mark_id DESC
            """,
            (sid,),
        )
        all_marks = cursor.fetchall()
        if all_marks:
            obt = sum(float(m["obtained_marks"]) for m in all_marks)
            tot = sum(float(m["total_marks"]) for m in all_marks)
            avg = round((obt / tot) * 100, 1) if tot > 0 else 0
            stats["overall_average"] = avg
            stats["overall_grade"], _ = compute_letter_grade(avg)
        recent_marks = all_marks[:5]

        cursor.execute(
            """
            SELECT sub.assignment_id, sub.obtained_marks, sub.feedback, sub.graded_at,
                   a.title AS assignment_title, a.max_marks, c.course_code,
                   t.full_name AS teacher_name
            FROM assignment_submissions sub
            INNER JOIN assignments a ON sub.assignment_id = a.assignment_id
            INNER JOIN courses c ON a.course_id = c.course_id
            LEFT JOIN teachers t ON sub.graded_by_teacher_id = t.teacher_id
            WHERE sub.student_id = %s AND sub.status = 'Graded'
            ORDER BY sub.graded_at DESC
            LIMIT 4
            """,
            (sid,),
        )
        recent_feedback = cursor.fetchall()
    except mysql.connector.Error as err:
        flash(format_db_error(err), "error")
    finally:
        close_db(conn, cursor)

    return render_template(
        "student/dashboard.html",
        active_page="student_dashboard",
        stats=stats,
        courses=courses,
        upcoming_assignments=upcoming_assignments,
        recent_marks=recent_marks,
        recent_feedback=recent_feedback,
    )


@student_bp.route("/courses")
@student_required
def courses():
    sid = _student_id()
    course_list = []
    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute(
            """
            SELECT
                c.course_id, c.course_code, c.course_name, c.credit_hours,
                d.department_name, e.section,
                GROUP_CONCAT(DISTINCT t.full_name ORDER BY t.full_name SEPARATOR ', ') AS teachers,
                (SELECT COUNT(*) FROM attendance a WHERE a.student_id = %s AND a.course_id = c.course_id) AS att_total,
                (SELECT COUNT(*) FROM attendance a WHERE a.student_id = %s AND a.course_id = c.course_id AND a.status IN ('Present', 'Late')) AS att_present,
                (SELECT COUNT(*) FROM assignments a WHERE a.course_id = c.course_id) AS assignment_count
            FROM enrollments e
            INNER JOIN courses c ON e.course_id = c.course_id
            INNER JOIN departments d ON c.department_id = d.department_id
            LEFT JOIN teacher_courses tc ON tc.course_id = c.course_id
            LEFT JOIN teachers t ON tc.teacher_id = t.teacher_id
            WHERE e.student_id = %s
            GROUP BY c.course_id, c.course_code, c.course_name, c.credit_hours,
                     d.department_name, e.section
            ORDER BY c.course_code ASC
            """,
            (sid, sid, sid),
        )
        course_list = cursor.fetchall()
        for c in course_list:
            c["att_rate"] = (
                round((c["att_present"] / c["att_total"]) * 100, 1)
                if c["att_total"] > 0
                else 0
            )
    except mysql.connector.Error as err:
        flash(format_db_error(err), "error")
    finally:
        close_db(conn, cursor)

    return render_template(
        "student/courses.html",
        active_page="student_courses",
        courses=course_list,
    )


@student_bp.route("/attendance")
@student_required
def attendance():
    sid = _student_id()
    per_course = []
    records = []
    overall = {"total": 0, "present": 0, "late": 0, "absent": 0, "rate": 0}

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)

        cursor.execute(
            """
            SELECT
                c.course_code, c.course_name,
                COUNT(a.attendance_id) AS total,
                COALESCE(SUM(CASE WHEN a.status = 'Present' THEN 1 ELSE 0 END), 0) AS present,
                COALESCE(SUM(CASE WHEN a.status = 'Late' THEN 1 ELSE 0 END), 0) AS late,
                COALESCE(SUM(CASE WHEN a.status = 'Absent' THEN 1 ELSE 0 END), 0) AS absent
            FROM enrollments e
            INNER JOIN courses c ON e.course_id = c.course_id
            LEFT JOIN attendance a ON a.course_id = c.course_id AND a.student_id = %s
            WHERE e.student_id = %s
            GROUP BY c.course_id, c.course_code, c.course_name
            ORDER BY c.course_code ASC
            """,
            (sid, sid),
        )
        per_course = cursor.fetchall()
        for row in per_course:
            tot = int(row["total"] or 0)
            pres = int(row["present"] or 0)
            late = int(row["late"] or 0)
            ab = int(row["absent"] or 0)
            row["rate"] = round(((pres + late) / tot) * 100, 1) if tot > 0 else 0
            overall["total"] += tot
            overall["present"] += pres
            overall["late"] += late
            overall["absent"] += ab
        overall["rate"] = (
            round(((overall["present"] + overall["late"]) / overall["total"]) * 100, 1)
            if overall["total"] > 0
            else 0
        )

        cursor.execute(
            """
            SELECT a.attendance_date, a.status, c.course_code, c.course_name,
                   t.full_name AS teacher_name
            FROM attendance a
            INNER JOIN courses c ON a.course_id = c.course_id
            LEFT JOIN teachers t ON a.marked_by_teacher_id = t.teacher_id
            WHERE a.student_id = %s
            ORDER BY a.attendance_date DESC, a.attendance_id DESC
            """,
            (sid,),
        )
        records = cursor.fetchall()
    except mysql.connector.Error as err:
        flash(format_db_error(err), "error")
    finally:
        close_db(conn, cursor)

    return render_template(
        "student/attendance.html",
        active_page="student_attendance",
        per_course=per_course,
        records=records,
        overall=overall,
    )


@student_bp.route("/assignments")
@student_required
def assignments():
    sid = _student_id()
    items = []
    counts = {"total": 0, "pending": 0, "submitted": 0, "graded": 0, "missed": 0}

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute(
            """
            SELECT
                a.assignment_id, a.title, a.description, a.due_date, a.max_marks,
                a.attachment_name, c.course_code, c.course_name,
                t.full_name AS teacher_name,
                sub.submission_id, sub.submitted_at, sub.status,
                sub.obtained_marks, sub.feedback
            FROM assignments a
            INNER JOIN enrollments e ON a.course_id = e.course_id AND e.student_id = %s
            INNER JOIN courses c ON a.course_id = c.course_id
            INNER JOIN teachers t ON a.teacher_id = t.teacher_id
            LEFT JOIN assignment_submissions sub
                ON sub.assignment_id = a.assignment_id AND sub.student_id = %s
            ORDER BY a.due_date DESC, a.assignment_id DESC
            """,
            (sid, sid),
        )
        items = cursor.fetchall()
        now = datetime.now()
        counts["total"] = len(items)
        for item in items:
            if item["submission_id"]:
                item["display_status"] = item["status"]
                if item["status"] == "Graded":
                    counts["graded"] += 1
                else:
                    counts["submitted"] += 1
            elif item["due_date"] and item["due_date"] < now:
                item["display_status"] = "Missed"
                counts["missed"] += 1
            else:
                item["display_status"] = "Pending"
                counts["pending"] += 1
    except mysql.connector.Error as err:
        flash(format_db_error(err), "error")
    finally:
        close_db(conn, cursor)

    return render_template(
        "student/assignments.html",
        active_page="student_assignments",
        assignments=items,
        counts=counts,
    )


@student_bp.route("/assignments/<int:assignment_id>")
@student_required
def assignment_detail(assignment_id):
    sid = _student_id()
    assignment = None
    submission = None

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute(
            """
            SELECT a.assignment_id, a.course_id, a.title, a.description, a.instructions,
                   a.due_date, a.max_marks, a.attachment_name,
                   c.course_code, c.course_name, t.full_name AS teacher_name
            FROM assignments a
            INNER JOIN courses c ON a.course_id = c.course_id
            INNER JOIN teachers t ON a.teacher_id = t.teacher_id
            WHERE a.assignment_id = %s
            """,
            (assignment_id,),
        )
        assignment = cursor.fetchone()
        if not assignment or not student_enrolled_in_course(cursor, sid, assignment["course_id"]):
            flash("Assignment not found or you are not enrolled in this course.", "error")
            return redirect(url_for("student.assignments"))

        cursor.execute(
            """
            SELECT sub.submission_id, sub.submission_text, sub.submission_url, sub.file_name,
                   sub.submitted_at, sub.updated_at, sub.obtained_marks, sub.feedback,
                   sub.graded_at, sub.status, t.full_name AS graded_by_name
            FROM assignment_submissions sub
            LEFT JOIN teachers t ON sub.graded_by_teacher_id = t.teacher_id
            WHERE sub.assignment_id = %s AND sub.student_id = %s
            """,
            (assignment_id, sid),
        )
        submission = cursor.fetchone()
        is_past_due = bool(assignment["due_date"] and assignment["due_date"] < datetime.now())
        assignment["is_past_due"] = is_past_due
        if submission:
            assignment["display_status"] = submission["status"]
        elif is_past_due:
            assignment["display_status"] = "Missed"
        else:
            assignment["display_status"] = "Pending"
    except mysql.connector.Error as err:
        flash(format_db_error(err), "error")
        return redirect(url_for("student.assignments"))
    finally:
        close_db(conn, cursor)

    return render_template(
        "student/assignment_detail.html",
        active_page="student_assignments",
        assignment=assignment,
        submission=submission,
    )


@student_bp.route("/assignments/<int:assignment_id>/submit", methods=["POST"])
@student_required
def submit_assignment(assignment_id):
    sid = _student_id()
    submission_text = request.form.get("submission_text", "").strip()
    submission_url = request.form.get("submission_url", "").strip()

    if submission_url and not is_safe_url(submission_url):
        flash("Submission URL must start with http:// or https://.", "error")
        return redirect(url_for("student.assignment_detail", assignment_id=assignment_id))

    f_name, f_mime, f_data, upload_err = read_optional_upload(request.files.get("submission_file"))
    if upload_err:
        flash(upload_err, "error")
        return redirect(url_for("student.assignment_detail", assignment_id=assignment_id))

    if not submission_text and not submission_url and f_data is None:
        flash("Please enter an answer, provide a link, or attach a file before submitting.", "error")
        return redirect(url_for("student.assignment_detail", assignment_id=assignment_id))

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute(
            "SELECT assignment_id, course_id, due_date FROM assignments WHERE assignment_id = %s",
            (assignment_id,),
        )
        assignment = cursor.fetchone()
        if not assignment or not student_enrolled_in_course(cursor, sid, assignment["course_id"]):
            flash("Assignment not found or access denied.", "error")
            return redirect(url_for("student.assignments"))

        status = "Late" if (assignment["due_date"] and assignment["due_date"] < datetime.now()) else "Submitted"

        cursor.execute(
            "SELECT submission_id, status FROM assignment_submissions WHERE assignment_id = %s AND student_id = %s",
            (assignment_id, sid),
        )
        existing = cursor.fetchone()
        if existing and existing["status"] == "Graded":
            flash("This assignment has already been graded and cannot be modified.", "error")
            return redirect(url_for("student.assignment_detail", assignment_id=assignment_id))

        if existing:
            if f_data is not None:
                cursor.execute(
                    """
                    UPDATE assignment_submissions
                    SET submission_text = %s, submission_url = %s,
                        file_name = %s, file_mime = %s, file_data = %s,
                        status = %s
                    WHERE submission_id = %s
                    """,
                    (submission_text or None, submission_url or None, f_name, f_mime, f_data, status, existing["submission_id"]),
                )
            else:
                cursor.execute(
                    """
                    UPDATE assignment_submissions
                    SET submission_text = %s, submission_url = %s, status = %s
                    WHERE submission_id = %s
                    """,
                    (submission_text or None, submission_url or None, status, existing["submission_id"]),
                )
            flash("Your submission has been updated.", "success")
        else:
            cursor.execute(
                """
                INSERT INTO assignment_submissions
                    (assignment_id, student_id, submission_text, submission_url,
                     file_name, file_mime, file_data, status)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (assignment_id, sid, submission_text or None, submission_url or None, f_name, f_mime, f_data, status),
            )
            msg = "Assignment submitted (marked Late)." if status == "Late" else "Assignment submitted successfully!"
            flash(msg, "success")

        conn.commit()
    except mysql.connector.Error as err:
        if conn:
            conn.rollback()
        flash(format_db_error(err), "error")
    finally:
        close_db(conn, cursor)

    return redirect(url_for("student.assignment_detail", assignment_id=assignment_id))


@student_bp.route("/marks")
@student_required
def marks():
    sid = _student_id()
    marks_list = []
    course_summaries = []
    overall = {"obtained": 0.0, "total": 0.0, "percentage": None, "grade": "N/A", "gpa": 0.0}

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)

        cursor.execute(
            """
            SELECT m.*, c.course_code, c.course_name, t.full_name AS teacher_name
            FROM marks m
            INNER JOIN courses c ON m.course_id = c.course_id
            INNER JOIN teachers t ON m.teacher_id = t.teacher_id
            WHERE m.student_id = %s
            ORDER BY c.course_code ASC, m.assessed_date DESC, m.mark_id DESC
            """,
            (sid,),
        )
        marks_list = cursor.fetchall()
        by_course = {}
        for m in marks_list:
            obt = float(m["obtained_marks"])
            tot = float(m["total_marks"])
            pct = round((obt / tot) * 100, 1) if tot > 0 else 0
            m["percentage"] = pct
            m["letter_grade"], _ = compute_letter_grade(pct)

            key = m["course_id"]
            if key not in by_course:
                by_course[key] = {
                    "course_code": m["course_code"],
                    "course_name": m["course_name"],
                    "obtained": 0.0,
                    "total": 0.0,
                    "count": 0,
                }
            by_course[key]["obtained"] += obt
            by_course[key]["total"] += tot
            by_course[key]["count"] += 1

        for summary in by_course.values():
            pct = round((summary["obtained"] / summary["total"]) * 100, 1) if summary["total"] > 0 else 0
            summary["percentage"] = pct
            summary["grade"], summary["gpa"] = compute_letter_grade(pct)
            course_summaries.append(summary)
            overall["obtained"] += summary["obtained"]
            overall["total"] += summary["total"]

        if overall["total"] > 0:
            pct = round((overall["obtained"] / overall["total"]) * 100, 1)
            overall["percentage"] = pct
            overall["grade"], overall["gpa"] = compute_letter_grade(pct)
    except mysql.connector.Error as err:
        flash(format_db_error(err), "error")
    finally:
        close_db(conn, cursor)

    return render_template(
        "student/marks.html",
        active_page="student_marks",
        marks=marks_list,
        course_summaries=course_summaries,
        overall=overall,
    )


@student_bp.route("/profile", methods=["GET", "POST"])
@student_required
def profile():
    sid = _student_id()
    student = None
    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)

        if request.method == "POST":
            current_pw = request.form.get("current_password", "")
            new_pw = request.form.get("new_password", "")
            confirm_pw = request.form.get("confirm_password", "")

            cursor.execute("SELECT password_hash FROM students WHERE student_id = %s", (sid,))
            row = cursor.fetchone()
            if not row or not check_password_hash(row["password_hash"] or "", current_pw):
                flash("Current password is incorrect.", "error")
            elif len(new_pw) < 6:
                flash("New password must be at least 6 characters long.", "error")
            elif new_pw != confirm_pw:
                flash("New password and confirmation do not match.", "error")
            else:
                cursor.execute(
                    "UPDATE students SET password_hash = %s WHERE student_id = %s",
                    (hash_password(new_pw), sid),
                )
                conn.commit()
                flash("Password updated successfully.", "success")

        cursor.execute(
            """
            SELECT s.student_id, s.full_name, s.email, s.phone, s.semester, s.enrollment_date,
                   d.department_name, d.department_code
            FROM students s
            INNER JOIN departments d ON s.department_id = d.department_id
            WHERE s.student_id = %s
            """,
            (sid,),
        )
        student = cursor.fetchone()
    except mysql.connector.Error as err:
        flash(format_db_error(err), "error")
    finally:
        close_db(conn, cursor)

    return render_template(
        "student/profile.html",
        active_page="student_profile",
        student=student,
    )
