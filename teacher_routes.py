from datetime import date, datetime

import mysql.connector
from flask import Blueprint, flash, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash

from auth_utils import (
    VALID_ASSESSMENT_TYPES,
    VALID_ATTENDANCE_STATUSES,
    close_db,
    compute_letter_grade,
    format_db_error,
    hash_password,
    is_valid_date,
    parse_datetime_local,
    parse_float_range,
    parse_positive_int,
    read_optional_upload,
    student_enrolled_in_course,
    teacher_assigned_courses,
    teacher_can_access_student,
    teacher_owns_course,
    teacher_required,
)
from db import get_db_connection

teacher_bp = Blueprint("teacher", __name__, url_prefix="/teacher")


def _teacher_id():
    return session.get("user_id")


@teacher_bp.route("/dashboard")
@teacher_required
def dashboard():
    tid = _teacher_id()
    stats = {
        "assigned_courses": 0,
        "total_students": 0,
        "assignments_created": 0,
        "pending_reviews": 0,
    }
    attendance_summary = {"total": 0, "present": 0, "late": 0, "absent": 0, "rate": 0}
    courses = []
    recent_submissions = []
    upcoming_assignments = []

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)

        courses = teacher_assigned_courses(cursor, tid)
        stats["assigned_courses"] = len(courses)

        cursor.execute(
            """
            SELECT COUNT(DISTINCT e.student_id) AS cnt
            FROM enrollments e
            INNER JOIN teacher_courses tc ON e.course_id = tc.course_id
            WHERE tc.teacher_id = %s
            """,
            (tid,),
        )
        stats["total_students"] = cursor.fetchone()["cnt"]

        cursor.execute(
            "SELECT COUNT(*) AS cnt FROM assignments WHERE teacher_id = %s",
            (tid,),
        )
        stats["assignments_created"] = cursor.fetchone()["cnt"]

        cursor.execute(
            """
            SELECT COUNT(*) AS cnt
            FROM assignment_submissions s
            INNER JOIN assignments a ON s.assignment_id = a.assignment_id
            WHERE a.teacher_id = %s AND s.status IN ('Submitted', 'Late')
            """,
            (tid,),
        )
        stats["pending_reviews"] = cursor.fetchone()["cnt"]

        cursor.execute(
            """
            SELECT
                COUNT(*) AS total,
                COALESCE(SUM(CASE WHEN a.status = 'Present' THEN 1 ELSE 0 END), 0) AS present,
                COALESCE(SUM(CASE WHEN a.status = 'Late' THEN 1 ELSE 0 END), 0) AS late,
                COALESCE(SUM(CASE WHEN a.status = 'Absent' THEN 1 ELSE 0 END), 0) AS absent
            FROM attendance a
            INNER JOIN (SELECT DISTINCT course_id FROM teacher_courses WHERE teacher_id = %s) tc
                ON a.course_id = tc.course_id
            """,
            (tid,),
        )
        row = cursor.fetchone()
        total = int(row["total"] or 0)
        present = int(row["present"] or 0)
        late = int(row["late"] or 0)
        absent = int(row["absent"] or 0)
        rate = round(((present + late) / total) * 100, 1) if total > 0 else 0
        attendance_summary = {
            "total": total,
            "present": present,
            "late": late,
            "absent": absent,
            "rate": rate,
        }

        cursor.execute(
            """
            SELECT
                sub.submission_id,
                sub.status,
                sub.submitted_at,
                sub.obtained_marks,
                a.assignment_id,
                a.title AS assignment_title,
                a.max_marks,
                c.course_code,
                st.full_name AS student_name
            FROM assignment_submissions sub
            INNER JOIN assignments a ON sub.assignment_id = a.assignment_id
            INNER JOIN courses c ON a.course_id = c.course_id
            INNER JOIN students st ON sub.student_id = st.student_id
            WHERE a.teacher_id = %s
            ORDER BY sub.submitted_at DESC, sub.submission_id DESC
            LIMIT 6
            """,
            (tid,),
        )
        recent_submissions = cursor.fetchall()

        cursor.execute(
            """
            SELECT
                a.assignment_id,
                a.title,
                a.due_date,
                a.max_marks,
                c.course_code,
                (SELECT COUNT(*) FROM assignment_submissions sub WHERE sub.assignment_id = a.assignment_id) AS submitted_count,
                (SELECT COUNT(*) FROM enrollments e WHERE e.course_id = a.course_id) AS enrolled_count
            FROM assignments a
            INNER JOIN courses c ON a.course_id = c.course_id
            WHERE a.teacher_id = %s
            ORDER BY a.due_date ASC
            LIMIT 5
            """,
            (tid,),
        )
        upcoming_assignments = cursor.fetchall()
    except mysql.connector.Error as err:
        flash(format_db_error(err), "error")
    finally:
        close_db(conn, cursor)

    return render_template(
        "teacher/dashboard.html",
        active_page="teacher_dashboard",
        stats=stats,
        attendance_summary=attendance_summary,
        courses=courses,
        recent_submissions=recent_submissions,
        upcoming_assignments=upcoming_assignments,
    )


# =============================================================================
# Assigned Courses & Workspace
# =============================================================================


@teacher_bp.route("/courses")
@teacher_required
def courses():
    tid = _teacher_id()
    course_list = []
    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        course_list = teacher_assigned_courses(cursor, tid)
    except mysql.connector.Error as err:
        flash(format_db_error(err), "error")
    finally:
        close_db(conn, cursor)

    return render_template(
        "teacher/courses.html",
        active_page="teacher_courses",
        courses=course_list,
    )


@teacher_bp.route("/courses/<int:course_id>")
@teacher_required
def course_detail(course_id):
    tid = _teacher_id()
    course = None
    enrolled_students = []
    assignments = []
    recent_attendance = []
    recent_marks = []

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        if not teacher_owns_course(cursor, tid, course_id):
            flash("You are not assigned to this course.", "error")
            return redirect(url_for("teacher.courses"))

        cursor.execute(
            """
            SELECT
                c.course_id, c.course_name, c.course_code, c.credit_hours,
                d.department_name, d.department_code,
                GROUP_CONCAT(DISTINCT tc.section ORDER BY tc.section SEPARATOR ', ') AS sections,
                MAX(tc.academic_term) AS academic_term
            FROM teacher_courses tc
            INNER JOIN courses c ON tc.course_id = c.course_id
            INNER JOIN departments d ON c.department_id = d.department_id
            WHERE tc.teacher_id = %s AND tc.course_id = %s
            GROUP BY c.course_id, c.course_name, c.course_code, c.credit_hours,
                     d.department_name, d.department_code
            """,
            (tid, course_id),
        )
        course = cursor.fetchone()

        cursor.execute(
            """
            SELECT
                s.student_id, s.full_name, s.email, s.phone, s.semester,
                d.department_code, e.section,
                (SELECT COUNT(*) FROM attendance a WHERE a.student_id = s.student_id AND a.course_id = %s) AS att_total,
                (SELECT COUNT(*) FROM attendance a WHERE a.student_id = s.student_id AND a.course_id = %s AND a.status IN ('Present', 'Late')) AS att_present
            FROM enrollments e
            INNER JOIN students s ON e.student_id = s.student_id
            INNER JOIN departments d ON s.department_id = d.department_id
            WHERE e.course_id = %s
            ORDER BY s.full_name ASC
            """,
            (course_id, course_id, course_id),
        )
        enrolled_students = cursor.fetchall()
        for stu in enrolled_students:
            stu["att_rate"] = (
                round((stu["att_present"] / stu["att_total"]) * 100, 1)
                if stu["att_total"] > 0
                else 0
            )

        cursor.execute(
            """
            SELECT
                a.assignment_id, a.title, a.due_date, a.max_marks,
                (SELECT COUNT(*) FROM assignment_submissions sub WHERE sub.assignment_id = a.assignment_id) AS submitted_count
            FROM assignments a
            WHERE a.course_id = %s AND a.teacher_id = %s
            ORDER BY a.due_date DESC
            """,
            (course_id, tid),
        )
        assignments = cursor.fetchall()

        cursor.execute(
            """
            SELECT a.attendance_id, a.attendance_date, a.status, s.full_name AS student_name
            FROM attendance a
            INNER JOIN students s ON a.student_id = s.student_id
            WHERE a.course_id = %s
            ORDER BY a.attendance_date DESC, a.attendance_id DESC
            LIMIT 10
            """,
            (course_id,),
        )
        recent_attendance = cursor.fetchall()

        cursor.execute(
            """
            SELECT m.mark_id, m.assessment_type, m.assessment_title,
                   m.obtained_marks, m.total_marks, m.assessed_date,
                   s.full_name AS student_name
            FROM marks m
            INNER JOIN students s ON m.student_id = s.student_id
            WHERE m.course_id = %s AND m.teacher_id = %s
            ORDER BY m.assessed_date DESC, m.mark_id DESC
            LIMIT 10
            """,
            (course_id, tid),
        )
        recent_marks = cursor.fetchall()
    except mysql.connector.Error as err:
        flash(format_db_error(err), "error")
        return redirect(url_for("teacher.courses"))
    finally:
        close_db(conn, cursor)

    return render_template(
        "teacher/course_detail.html",
        active_page="teacher_courses",
        course=course,
        students=enrolled_students,
        assignments=assignments,
        recent_attendance=recent_attendance,
        recent_marks=recent_marks,
    )


# =============================================================================
# Student Roster & Details (Scoped to Assigned Courses)
# =============================================================================


@teacher_bp.route("/students")
@teacher_required
def students():
    tid = _teacher_id()
    course_filter = parse_positive_int(request.args.get("course_id"))
    search_query = request.args.get("q", "").strip()
    courses = []
    student_list = []

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        courses = teacher_assigned_courses(cursor, tid)

        params = [tid]
        where_clauses = ["tc.teacher_id = %s"]
        if course_filter:
            if not teacher_owns_course(cursor, tid, course_filter):
                flash("You do not have access to students in that course.", "error")
                return redirect(url_for("teacher.students"))
            where_clauses.append("e.course_id = %s")
            params.append(course_filter)

        if search_query:
            like = f"%{search_query}%"
            where_clauses.append("(s.full_name LIKE %s OR s.email LIKE %s OR CAST(s.student_id AS CHAR) LIKE %s)")
            params.extend([like, like, like])

        sql = f"""
            SELECT
                s.student_id,
                s.full_name,
                s.email,
                s.phone,
                s.semester,
                s.enrollment_date,
                d.department_name,
                d.department_code,
                GROUP_CONCAT(DISTINCT c.course_code ORDER BY c.course_code SEPARATOR ', ') AS enrolled_courses
            FROM enrollments e
            INNER JOIN teacher_courses tc ON e.course_id = tc.course_id
            INNER JOIN students s ON e.student_id = s.student_id
            INNER JOIN departments d ON s.department_id = d.department_id
            INNER JOIN courses c ON e.course_id = c.course_id
            WHERE {' AND '.join(where_clauses)}
            GROUP BY s.student_id, s.full_name, s.email, s.phone, s.semester,
                     s.enrollment_date, d.department_name, d.department_code
            ORDER BY s.full_name ASC
        """
        cursor.execute(sql, tuple(params))
        student_list = cursor.fetchall()
    except mysql.connector.Error as err:
        flash(format_db_error(err), "error")
    finally:
        close_db(conn, cursor)

    return render_template(
        "teacher/students.html",
        active_page="teacher_students",
        courses=courses,
        students=student_list,
        selected_course_id=course_filter,
        search_query=search_query,
    )


@teacher_bp.route("/students/<int:student_id>")
@teacher_required
def student_detail(student_id):
    tid = _teacher_id()
    student = None
    shared_courses = []
    attendance_records = []
    submissions = []
    marks_list = []
    att_stats = {"total": 0, "present": 0, "late": 0, "absent": 0, "rate": 0}
    overall_avg = None

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)

        if not teacher_can_access_student(cursor, tid, student_id):
            flash("You can only view students enrolled in your assigned courses.", "error")
            return redirect(url_for("teacher.students"))

        cursor.execute(
            """
            SELECT s.student_id, s.full_name, s.email, s.phone, s.semester, s.enrollment_date,
                   d.department_name, d.department_code
            FROM students s
            INNER JOIN departments d ON s.department_id = d.department_id
            WHERE s.student_id = %s
            """,
            (student_id,),
        )
        student = cursor.fetchone()

        cursor.execute(
            """
            SELECT DISTINCT c.course_id, c.course_code, c.course_name, e.section
            FROM enrollments e
            INNER JOIN teacher_courses tc ON e.course_id = tc.course_id
            INNER JOIN courses c ON e.course_id = c.course_id
            WHERE tc.teacher_id = %s AND e.student_id = %s
            ORDER BY c.course_code ASC
            """,
            (tid, student_id),
        )
        shared_courses = cursor.fetchall()

        cursor.execute(
            """
            SELECT a.attendance_date, a.status, c.course_code, c.course_name
            FROM attendance a
            INNER JOIN (SELECT DISTINCT course_id FROM teacher_courses WHERE teacher_id = %s) tc
                ON a.course_id = tc.course_id
            INNER JOIN courses c ON a.course_id = c.course_id
            WHERE a.student_id = %s
            ORDER BY a.attendance_date DESC
            """,
            (tid, student_id),
        )
        attendance_records = cursor.fetchall()
        total = len(attendance_records)
        present = sum(1 for r in attendance_records if r["status"] == "Present")
        late = sum(1 for r in attendance_records if r["status"] == "Late")
        absent = sum(1 for r in attendance_records if r["status"] == "Absent")
        att_stats = {
            "total": total,
            "present": present,
            "late": late,
            "absent": absent,
            "rate": round(((present + late) / total) * 100, 1) if total else 0,
        }

        cursor.execute(
            """
            SELECT
                a.assignment_id, a.title, a.due_date, a.max_marks, c.course_code,
                sub.submission_id, sub.status, sub.submitted_at, sub.obtained_marks, sub.feedback
            FROM assignments a
            INNER JOIN enrollments e ON a.course_id = e.course_id AND e.student_id = %s
            INNER JOIN courses c ON a.course_id = c.course_id
            LEFT JOIN assignment_submissions sub
                ON sub.assignment_id = a.assignment_id AND sub.student_id = %s
            WHERE a.teacher_id = %s
            ORDER BY a.due_date DESC
            """,
            (student_id, student_id, tid),
        )
        now = datetime.now()
        submissions = cursor.fetchall()
        for item in submissions:
            if item["submission_id"]:
                item["display_status"] = item["status"]
            elif item["due_date"] and item["due_date"] < now:
                item["display_status"] = "Missed"
            else:
                item["display_status"] = "Pending"

        cursor.execute(
            """
            SELECT m.*, c.course_code, c.course_name
            FROM marks m
            INNER JOIN courses c ON m.course_id = c.course_id
            WHERE m.student_id = %s AND m.teacher_id = %s
            ORDER BY m.assessed_date DESC, m.mark_id DESC
            """,
            (student_id, tid),
        )
        marks_list = cursor.fetchall()
        if marks_list:
            tot_obt = sum(float(m["obtained_marks"]) for m in marks_list)
            tot_max = sum(float(m["total_marks"]) for m in marks_list)
            overall_avg = round((tot_obt / tot_max) * 100, 1) if tot_max > 0 else 0
    except mysql.connector.Error as err:
        flash(format_db_error(err), "error")
        return redirect(url_for("teacher.students"))
    finally:
        close_db(conn, cursor)

    letter, gpa = compute_letter_grade(overall_avg)
    return render_template(
        "teacher/student_detail.html",
        active_page="teacher_students",
        student=student,
        shared_courses=shared_courses,
        attendance_records=attendance_records,
        att_stats=att_stats,
        submissions=submissions,
        marks=marks_list,
        overall_avg=overall_avg,
        overall_grade=letter,
        overall_gpa=gpa,
    )


# =============================================================================
# Attendance Management (Present / Absent / Late, Daily Bulk & Edit)
# =============================================================================


@teacher_bp.route("/attendance")
@teacher_required
def attendance():
    tid = _teacher_id()
    selected_course_id = parse_positive_int(request.args.get("course_id"))
    selected_date = request.args.get("date", date.today().isoformat()).strip()
    if not is_valid_date(selected_date):
        selected_date = date.today().isoformat()

    courses = []
    roster = []
    records = []

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        courses = teacher_assigned_courses(cursor, tid)

        if selected_course_id is None and courses:
            selected_course_id = courses[0]["course_id"]

        if selected_course_id:
            if not teacher_owns_course(cursor, tid, selected_course_id):
                flash("You are not assigned to that course.", "error")
                return redirect(url_for("teacher.attendance"))

            cursor.execute(
                """
                SELECT
                    s.student_id, s.full_name, s.email, d.department_code, e.section,
                    a.attendance_id, a.status AS existing_status
                FROM enrollments e
                INNER JOIN students s ON e.student_id = s.student_id
                INNER JOIN departments d ON s.department_id = d.department_id
                LEFT JOIN attendance a
                    ON a.student_id = s.student_id
                   AND a.course_id = e.course_id
                   AND a.attendance_date = %s
                WHERE e.course_id = %s
                ORDER BY s.full_name ASC
                """,
                (selected_date, selected_course_id),
            )
            roster = cursor.fetchall()

        params = [tid]
        extra = ""
        if selected_course_id:
            extra = "AND a.course_id = %s"
            params.append(selected_course_id)

        cursor.execute(
            f"""
            SELECT
                a.attendance_id, a.attendance_date, a.status,
                s.student_id, s.full_name AS student_name,
                c.course_id, c.course_code, c.course_name
            FROM attendance a
            INNER JOIN (SELECT DISTINCT course_id FROM teacher_courses WHERE teacher_id = %s) tc
                ON a.course_id = tc.course_id
            INNER JOIN students s ON a.student_id = s.student_id
            INNER JOIN courses c ON a.course_id = c.course_id
            WHERE 1=1 {extra}
            ORDER BY a.attendance_date DESC, s.full_name ASC
            LIMIT 100
            """,
            tuple(params),
        )
        records = cursor.fetchall()
    except mysql.connector.Error as err:
        flash(format_db_error(err), "error")
    finally:
        close_db(conn, cursor)

    return render_template(
        "teacher/attendance.html",
        active_page="teacher_attendance",
        courses=courses,
        selected_course_id=selected_course_id,
        selected_date=selected_date,
        roster=roster,
        records=records,
    )


@teacher_bp.route("/attendance/bulk-mark", methods=["POST"])
@teacher_required
def bulk_mark_attendance():
    tid = _teacher_id()
    course_id = parse_positive_int(request.form.get("course_id"))
    attendance_date = request.form.get("attendance_date", "").strip()

    if not course_id or not is_valid_date(attendance_date):
        flash("Please select a valid course and date.", "error")
        return redirect(url_for("teacher.attendance"))

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)

        if not teacher_owns_course(cursor, tid, course_id):
            flash("Unauthorized: you can only mark attendance for your assigned courses.", "error")
            return redirect(url_for("teacher.attendance"))

        cursor.execute(
            "SELECT student_id FROM enrollments WHERE course_id = %s",
            (course_id,),
        )
        enrolled_ids = {row["student_id"] for row in cursor.fetchall()}

        saved_count = 0
        for student_id in enrolled_ids:
            status = request.form.get(f"status_{student_id}", "").strip()
            if status not in VALID_ATTENDANCE_STATUSES:
                continue
            cursor.execute(
                """
                INSERT INTO attendance
                    (student_id, course_id, attendance_date, status, marked_by_teacher_id)
                VALUES (%s, %s, %s, %s, %s)
                ON DUPLICATE KEY UPDATE
                    status = VALUES(status),
                    marked_by_teacher_id = VALUES(marked_by_teacher_id)
                """,
                (student_id, course_id, attendance_date, status, tid),
            )
            saved_count += 1

        conn.commit()
        if saved_count:
            flash(f"Attendance saved for {saved_count} student(s) on {attendance_date}.", "success")
        else:
            flash("No attendance statuses were selected.", "error")
    except mysql.connector.Error as err:
        if conn:
            conn.rollback()
        flash(format_db_error(err), "error")
    finally:
        close_db(conn, cursor)

    return redirect(url_for("teacher.attendance", course_id=course_id, date=attendance_date))


@teacher_bp.route("/attendance/update/<int:attendance_id>", methods=["POST"])
@teacher_required
def update_attendance(attendance_id):
    tid = _teacher_id()
    new_status = request.form.get("status", "").strip()
    if new_status not in VALID_ATTENDANCE_STATUSES:
        flash("Invalid attendance status.", "error")
        return redirect(url_for("teacher.attendance"))

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute(
            "SELECT attendance_id, course_id, attendance_date FROM attendance WHERE attendance_id = %s",
            (attendance_id,),
        )
        record = cursor.fetchone()
        if not record:
            flash("Attendance record not found.", "error")
            return redirect(url_for("teacher.attendance"))
        if not teacher_owns_course(cursor, tid, record["course_id"]):
            flash("Unauthorized: you cannot update attendance for this course.", "error")
            return redirect(url_for("teacher.attendance"))

        cursor.execute(
            """
            UPDATE attendance
            SET status = %s, marked_by_teacher_id = %s
            WHERE attendance_id = %s
            """,
            (new_status, tid, attendance_id),
        )
        conn.commit()
        flash("Attendance updated successfully.", "success")
        return redirect(
            url_for("teacher.attendance", course_id=record["course_id"], date=str(record["attendance_date"]))
        )
    except mysql.connector.Error as err:
        if conn:
            conn.rollback()
        flash(format_db_error(err), "error")
    finally:
        close_db(conn, cursor)

    return redirect(url_for("teacher.attendance"))


# =============================================================================
# Assignment Management & Grading
# =============================================================================


@teacher_bp.route("/assignments")
@teacher_required
def assignments():
    tid = _teacher_id()
    course_filter = parse_positive_int(request.args.get("course_id"))
    courses = []
    assignment_list = []

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        courses = teacher_assigned_courses(cursor, tid)

        params = [tid]
        extra = ""
        if course_filter:
            if not teacher_owns_course(cursor, tid, course_filter):
                flash("You are not assigned to that course.", "error")
                return redirect(url_for("teacher.assignments"))
            extra = "AND a.course_id = %s"
            params.append(course_filter)

        cursor.execute(
            f"""
            SELECT
                a.assignment_id, a.course_id, a.title, a.description, a.instructions,
                a.due_date, a.max_marks, a.attachment_name, a.created_at,
                c.course_code, c.course_name,
                (SELECT COUNT(*) FROM enrollments e WHERE e.course_id = a.course_id) AS enrolled_count,
                (SELECT COUNT(*) FROM assignment_submissions sub WHERE sub.assignment_id = a.assignment_id) AS submitted_count,
                (SELECT COUNT(*) FROM assignment_submissions sub WHERE sub.assignment_id = a.assignment_id AND sub.status = 'Graded') AS graded_count
            FROM assignments a
            INNER JOIN courses c ON a.course_id = c.course_id
            WHERE a.teacher_id = %s {extra}
            ORDER BY a.due_date DESC, a.assignment_id DESC
            """,
            tuple(params),
        )
        assignment_list = cursor.fetchall()
        now = datetime.now()
        for item in assignment_list:
            item["missed_count"] = (
                max(0, item["enrolled_count"] - item["submitted_count"])
                if item["due_date"] and item["due_date"] < now
                else 0
            )
            item["is_past_due"] = bool(item["due_date"] and item["due_date"] < now)
    except mysql.connector.Error as err:
        flash(format_db_error(err), "error")
    finally:
        close_db(conn, cursor)

    default_due = date.today().isoformat() + "T23:59"
    return render_template(
        "teacher/assignments.html",
        active_page="teacher_assignments",
        courses=courses,
        assignments=assignment_list,
        selected_course_id=course_filter,
        default_due=default_due,
    )


@teacher_bp.route("/assignments/create", methods=["POST"])
@teacher_required
def create_assignment():
    tid = _teacher_id()
    course_id = parse_positive_int(request.form.get("course_id"))
    title = request.form.get("title", "").strip()
    description = request.form.get("description", "").strip()
    instructions = request.form.get("instructions", "").strip()
    due_date = parse_datetime_local(request.form.get("due_date", ""))
    max_marks = parse_float_range(request.form.get("max_marks", "100"), min_val=1.0, max_val=1000.0)

    if not course_id or not title or not description or not due_date or max_marks is None:
        flash("Course, title, description, valid due date, and max marks are required.", "error")
        return redirect(url_for("teacher.assignments"))

    att_name, att_mime, att_data, upload_err = read_optional_upload(request.files.get("attachment"))
    if upload_err:
        flash(upload_err, "error")
        return redirect(url_for("teacher.assignments"))

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        if not teacher_owns_course(cursor, tid, course_id):
            flash("Unauthorized: you can only create assignments for your assigned courses.", "error")
            return redirect(url_for("teacher.assignments"))

        cursor.execute(
            """
            INSERT INTO assignments
                (course_id, teacher_id, title, description, instructions, due_date, max_marks,
                 attachment_name, attachment_mime, attachment_data)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                course_id,
                tid,
                title,
                description,
                instructions or None,
                due_date.strftime("%Y-%m-%d %H:%M:%S"),
                max_marks,
                att_name,
                att_mime,
                att_data,
            ),
        )
        conn.commit()
        flash("Assignment created and published to enrolled students.", "success")
    except mysql.connector.Error as err:
        if conn:
            conn.rollback()
        flash(format_db_error(err), "error")
    finally:
        close_db(conn, cursor)

    return redirect(url_for("teacher.assignments", course_id=course_id))


@teacher_bp.route("/assignments/<int:assignment_id>/edit", methods=["GET", "POST"])
@teacher_required
def edit_assignment(assignment_id):
    tid = _teacher_id()
    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute(
            """
            SELECT assignment_id, course_id, teacher_id, title, description,
                   instructions, due_date, max_marks, attachment_name
            FROM assignments
            WHERE assignment_id = %s AND teacher_id = %s
            """,
            (assignment_id, tid),
        )
        assignment = cursor.fetchone()
        if not assignment:
            flash("Assignment not found or access denied.", "error")
            return redirect(url_for("teacher.assignments"))

        if request.method == "POST":
            title = request.form.get("title", "").strip()
            description = request.form.get("description", "").strip()
            instructions = request.form.get("instructions", "").strip()
            due_date = parse_datetime_local(request.form.get("due_date", ""))
            max_marks = parse_float_range(request.form.get("max_marks"), min_val=1.0, max_val=1000.0)

            if not title or not description or not due_date or max_marks is None:
                flash("Title, description, valid due date, and max marks are required.", "error")
            else:
                att_name, att_mime, att_data, upload_err = read_optional_upload(
                    request.files.get("attachment")
                )
                if upload_err:
                    flash(upload_err, "error")
                else:
                    if att_data is not None:
                        cursor.execute(
                            """
                            UPDATE assignments
                            SET title = %s, description = %s, instructions = %s,
                                due_date = %s, max_marks = %s,
                                attachment_name = %s, attachment_mime = %s, attachment_data = %s
                            WHERE assignment_id = %s AND teacher_id = %s
                            """,
                            (
                                title,
                                description,
                                instructions or None,
                                due_date.strftime("%Y-%m-%d %H:%M:%S"),
                                max_marks,
                                att_name,
                                att_mime,
                                att_data,
                                assignment_id,
                                tid,
                            ),
                        )
                    else:
                        cursor.execute(
                            """
                            UPDATE assignments
                            SET title = %s, description = %s, instructions = %s,
                                due_date = %s, max_marks = %s
                            WHERE assignment_id = %s AND teacher_id = %s
                            """,
                            (
                                title,
                                description,
                                instructions or None,
                                due_date.strftime("%Y-%m-%d %H:%M:%S"),
                                max_marks,
                                assignment_id,
                                tid,
                            ),
                        )
                    conn.commit()
                    flash("Assignment updated successfully.", "success")
                    return redirect(url_for("teacher.assignments", course_id=assignment["course_id"]))

        courses = teacher_assigned_courses(cursor, tid)
        due_input = assignment["due_date"].strftime("%Y-%m-%dT%H:%M") if assignment["due_date"] else ""
        return render_template(
            "teacher/edit_assignment.html",
            active_page="teacher_assignments",
            assignment=assignment,
            courses=courses,
            due_input=due_input,
        )
    except mysql.connector.Error as err:
        if conn:
            conn.rollback()
        flash(format_db_error(err), "error")
        return redirect(url_for("teacher.assignments"))
    finally:
        close_db(conn, cursor)


@teacher_bp.route("/assignments/<int:assignment_id>/delete", methods=["POST"])
@teacher_required
def delete_assignment(assignment_id):
    tid = _teacher_id()
    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            "DELETE FROM assignments WHERE assignment_id = %s AND teacher_id = %s",
            (assignment_id, tid),
        )
        conn.commit()
        if cursor.rowcount > 0:
            flash("Assignment deleted successfully.", "success")
        else:
            flash("Assignment not found or access denied.", "error")
    except mysql.connector.Error as err:
        if conn:
            conn.rollback()
        flash(format_db_error(err), "error")
    finally:
        close_db(conn, cursor)
    return redirect(url_for("teacher.assignments"))


@teacher_bp.route("/assignments/<int:assignment_id>/submissions")
@teacher_required
def assignment_submissions(assignment_id):
    tid = _teacher_id()
    assignment = None
    rows = []
    summary = {"enrolled": 0, "submitted": 0, "graded": 0, "missed": 0, "pending": 0}

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute(
            """
            SELECT a.assignment_id, a.course_id, a.teacher_id, a.title, a.description,
                   a.instructions, a.due_date, a.max_marks, a.attachment_name,
                   c.course_code, c.course_name
            FROM assignments a
            INNER JOIN courses c ON a.course_id = c.course_id
            WHERE a.assignment_id = %s AND a.teacher_id = %s
            """,
            (assignment_id, tid),
        )
        assignment = cursor.fetchone()
        if not assignment:
            flash("Assignment not found or access denied.", "error")
            return redirect(url_for("teacher.assignments"))

        cursor.execute(
            """
            SELECT
                s.student_id, s.full_name, s.email, d.department_code, e.section,
                sub.submission_id, sub.submission_text, sub.submission_url, sub.file_name,
                sub.submitted_at, sub.obtained_marks, sub.feedback, sub.graded_at, sub.status
            FROM enrollments e
            INNER JOIN students s ON e.student_id = s.student_id
            INNER JOIN departments d ON s.department_id = d.department_id
            LEFT JOIN assignment_submissions sub
                ON sub.assignment_id = %s AND sub.student_id = s.student_id
            WHERE e.course_id = %s
            ORDER BY (sub.submission_id IS NULL) ASC, s.full_name ASC
            """,
            (assignment_id, assignment["course_id"]),
        )
        rows = cursor.fetchall()
        now = datetime.now()
        summary["enrolled"] = len(rows)
        for row in rows:
            if row["submission_id"]:
                summary["submitted"] += 1
                if row["status"] == "Graded":
                    summary["graded"] += 1
                row["display_status"] = row["status"]
            elif assignment["due_date"] and assignment["due_date"] < now:
                summary["missed"] += 1
                row["display_status"] = "Missed"
            else:
                summary["pending"] += 1
                row["display_status"] = "Pending"
    except mysql.connector.Error as err:
        flash(format_db_error(err), "error")
        return redirect(url_for("teacher.assignments"))
    finally:
        close_db(conn, cursor)

    return render_template(
        "teacher/submissions.html",
        active_page="teacher_assignments",
        assignment=assignment,
        rows=rows,
        summary=summary,
    )


@teacher_bp.route("/submissions/<int:submission_id>/grade", methods=["POST"])
@teacher_required
def grade_submission(submission_id):
    tid = _teacher_id()
    feedback = request.form.get("feedback", "").strip()
    sync_marks = request.form.get("sync_to_marks") == "1"

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute(
            """
            SELECT
                sub.submission_id, sub.assignment_id, sub.student_id,
                a.course_id, a.teacher_id, a.title, a.max_marks
            FROM assignment_submissions sub
            INNER JOIN assignments a ON sub.assignment_id = a.assignment_id
            WHERE sub.submission_id = %s AND a.teacher_id = %s
            """,
            (submission_id, tid),
        )
        sub = cursor.fetchone()
        if not sub:
            flash("Submission not found or access denied.", "error")
            return redirect(url_for("teacher.assignments"))

        obtained = parse_float_range(
            request.form.get("obtained_marks"), min_val=0.0, max_val=float(sub["max_marks"])
        )
        if obtained is None:
            flash(f"Marks must be between 0 and {sub['max_marks']}.", "error")
            return redirect(url_for("teacher.assignment_submissions", assignment_id=sub["assignment_id"]))

        cursor.execute(
            """
            UPDATE assignment_submissions
            SET obtained_marks = %s,
                feedback = %s,
                status = 'Graded',
                graded_by_teacher_id = %s,
                graded_at = NOW()
            WHERE submission_id = %s
            """,
            (obtained, feedback or None, tid, submission_id),
        )

        if sync_marks:
            cursor.execute(
                """
                INSERT INTO marks
                    (student_id, course_id, teacher_id, assessment_type, assessment_title,
                     obtained_marks, total_marks, remarks, assessed_date)
                VALUES (%s, %s, %s, 'Assignment', %s, %s, %s, %s, %s)
                ON DUPLICATE KEY UPDATE
                    obtained_marks = VALUES(obtained_marks),
                    total_marks = VALUES(total_marks),
                    remarks = VALUES(remarks),
                    teacher_id = VALUES(teacher_id),
                    assessed_date = VALUES(assessed_date)
                """,
                (
                    sub["student_id"],
                    sub["course_id"],
                    tid,
                    sub["title"][:150],
                    obtained,
                    sub["max_marks"],
                    feedback or None,
                    date.today().isoformat(),
                ),
            )

        conn.commit()
        flash("Submission graded and feedback saved.", "success")
        return redirect(url_for("teacher.assignment_submissions", assignment_id=sub["assignment_id"]))
    except mysql.connector.Error as err:
        if conn:
            conn.rollback()
        flash(format_db_error(err), "error")
    finally:
        close_db(conn, cursor)

    return redirect(url_for("teacher.assignments"))


# =============================================================================
# Marks Management (Quiz, Assignment, Midterm, Final)
# =============================================================================


@teacher_bp.route("/marks")
@teacher_required
def marks():
    tid = _teacher_id()
    course_filter = parse_positive_int(request.args.get("course_id"))
    type_filter = request.args.get("type", "").strip()
    if type_filter and type_filter not in VALID_ASSESSMENT_TYPES:
        type_filter = ""

    courses = []
    enrolled_students = []
    marks_list = []
    student_summaries = []
    edit_mark = None
    edit_id = parse_positive_int(request.args.get("edit_id"))

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        courses = teacher_assigned_courses(cursor, tid)

        if course_filter is None and courses:
            course_filter = courses[0]["course_id"]

        if course_filter:
            if not teacher_owns_course(cursor, tid, course_filter):
                flash("Unauthorized: you can only manage marks for your assigned courses.", "error")
                return redirect(url_for("teacher.marks"))

            cursor.execute(
                """
                SELECT s.student_id, s.full_name, d.department_code
                FROM enrollments e
                INNER JOIN students s ON e.student_id = s.student_id
                INNER JOIN departments d ON s.department_id = d.department_id
                WHERE e.course_id = %s
                ORDER BY s.full_name ASC
                """,
                (course_filter,),
            )
            enrolled_students = cursor.fetchall()

        params = [tid]
        where_clauses = ["m.teacher_id = %s"]
        if course_filter:
            where_clauses.append("m.course_id = %s")
            params.append(course_filter)
        if type_filter:
            where_clauses.append("m.assessment_type = %s")
            params.append(type_filter)

        cursor.execute(
            f"""
            SELECT m.*, s.full_name AS student_name, c.course_code, c.course_name
            FROM marks m
            INNER JOIN students s ON m.student_id = s.student_id
            INNER JOIN courses c ON m.course_id = c.course_id
            WHERE {' AND '.join(where_clauses)}
            ORDER BY m.assessed_date DESC, m.mark_id DESC
            """,
            tuple(params),
        )
        marks_list = cursor.fetchall()
        for m in marks_list:
            pct = round((float(m["obtained_marks"]) / float(m["total_marks"])) * 100, 1) if float(m["total_marks"]) > 0 else 0
            m["percentage"] = pct
            m["letter_grade"], _ = compute_letter_grade(pct)

        if course_filter:
            cursor.execute(
                """
                SELECT
                    s.student_id, s.full_name,
                    COALESCE(SUM(m.obtained_marks), 0) AS total_obtained,
                    COALESCE(SUM(m.total_marks), 0) AS total_possible,
                    COUNT(m.mark_id) AS assessment_count
                FROM enrollments e
                INNER JOIN students s ON e.student_id = s.student_id
                LEFT JOIN marks m
                    ON m.student_id = s.student_id
                   AND m.course_id = e.course_id
                   AND m.teacher_id = %s
                WHERE e.course_id = %s
                GROUP BY s.student_id, s.full_name
                ORDER BY s.full_name ASC
                """,
                (tid, course_filter),
            )
            student_summaries = cursor.fetchall()
            for row in student_summaries:
                if row["total_possible"] and float(row["total_possible"]) > 0:
                    pct = round((float(row["total_obtained"]) / float(row["total_possible"])) * 100, 1)
                    row["percentage"] = pct
                    row["letter_grade"], row["gpa"] = compute_letter_grade(pct)
                else:
                    row["percentage"] = None
                    row["letter_grade"] = "N/A"
                    row["gpa"] = 0.0

        if edit_id:
            cursor.execute(
                "SELECT * FROM marks WHERE mark_id = %s AND teacher_id = %s",
                (edit_id, tid),
            )
            edit_mark = cursor.fetchone()
    except mysql.connector.Error as err:
        flash(format_db_error(err), "error")
    finally:
        close_db(conn, cursor)

    return render_template(
        "teacher/marks.html",
        active_page="teacher_marks",
        courses=courses,
        selected_course_id=course_filter,
        type_filter=type_filter,
        students=enrolled_students,
        marks=marks_list,
        student_summaries=student_summaries,
        edit_mark=edit_mark,
        assessment_types=VALID_ASSESSMENT_TYPES,
        today_date=date.today().isoformat(),
    )


@teacher_bp.route("/marks/add", methods=["POST"])
@teacher_required
def add_mark():
    tid = _teacher_id()
    course_id = parse_positive_int(request.form.get("course_id"))
    student_id = parse_positive_int(request.form.get("student_id"))
    assessment_type = request.form.get("assessment_type", "").strip()
    assessment_title = request.form.get("assessment_title", "").strip()
    total_marks = parse_float_range(request.form.get("total_marks"), min_val=0.5, max_val=1000.0)
    obtained_marks = parse_float_range(request.form.get("obtained_marks"), min_val=0.0, max_val=1000.0)
    remarks = request.form.get("remarks", "").strip()
    assessed_date = request.form.get("assessed_date", date.today().isoformat()).strip()

    if not course_id or not student_id:
        flash("Please select both a course and a student.", "error")
        return redirect(url_for("teacher.marks"))
    if assessment_type not in VALID_ASSESSMENT_TYPES or not assessment_title:
        flash("Please provide a valid assessment type and title.", "error")
        return redirect(url_for("teacher.marks", course_id=course_id))
    if total_marks is None or obtained_marks is None or obtained_marks > total_marks:
        flash("Obtained marks must be between 0 and total marks.", "error")
        return redirect(url_for("teacher.marks", course_id=course_id))
    if not is_valid_date(assessed_date):
        flash("Please provide a valid assessment date.", "error")
        return redirect(url_for("teacher.marks", course_id=course_id))

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)

        if not teacher_owns_course(cursor, tid, course_id):
            flash("Unauthorized: you can only add marks for your assigned courses.", "error")
            return redirect(url_for("teacher.marks"))
        if not student_enrolled_in_course(cursor, student_id, course_id):
            flash("Unauthorized: student is not enrolled in this course.", "error")
            return redirect(url_for("teacher.marks", course_id=course_id))

        cursor.execute(
            """
            INSERT INTO marks
                (student_id, course_id, teacher_id, assessment_type, assessment_title,
                 obtained_marks, total_marks, remarks, assessed_date)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON DUPLICATE KEY UPDATE
                obtained_marks = VALUES(obtained_marks),
                total_marks = VALUES(total_marks),
                remarks = VALUES(remarks),
                assessed_date = VALUES(assessed_date),
                teacher_id = VALUES(teacher_id)
            """,
            (
                student_id,
                course_id,
                tid,
                assessment_type,
                assessment_title,
                obtained_marks,
                total_marks,
                remarks or None,
                assessed_date,
            ),
        )
        conn.commit()
        flash("Marks saved successfully.", "success")
    except mysql.connector.Error as err:
        if conn:
            conn.rollback()
        flash(format_db_error(err), "error")
    finally:
        close_db(conn, cursor)

    return redirect(url_for("teacher.marks", course_id=course_id))


@teacher_bp.route("/marks/edit/<int:mark_id>", methods=["POST"])
@teacher_required
def edit_mark(mark_id):
    tid = _teacher_id()
    assessment_type = request.form.get("assessment_type", "").strip()
    assessment_title = request.form.get("assessment_title", "").strip()
    total_marks = parse_float_range(request.form.get("total_marks"), min_val=0.5, max_val=1000.0)
    obtained_marks = parse_float_range(request.form.get("obtained_marks"), min_val=0.0, max_val=1000.0)
    remarks = request.form.get("remarks", "").strip()
    assessed_date = request.form.get("assessed_date", date.today().isoformat()).strip()

    if assessment_type not in VALID_ASSESSMENT_TYPES or not assessment_title:
        flash("Valid assessment type and title are required.", "error")
        return redirect(url_for("teacher.marks"))
    if total_marks is None or obtained_marks is None or obtained_marks > total_marks:
        flash("Obtained marks must be between 0 and total marks.", "error")
        return redirect(url_for("teacher.marks", edit_id=mark_id))
    if not is_valid_date(assessed_date):
        flash("Please provide a valid assessment date.", "error")
        return redirect(url_for("teacher.marks", edit_id=mark_id))

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute(
            "SELECT mark_id, course_id FROM marks WHERE mark_id = %s AND teacher_id = %s",
            (mark_id, tid),
        )
        existing = cursor.fetchone()
        if not existing:
            flash("Mark record not found or access denied.", "error")
            return redirect(url_for("teacher.marks"))

        cursor.execute(
            """
            UPDATE marks
            SET assessment_type = %s,
                assessment_title = %s,
                obtained_marks = %s,
                total_marks = %s,
                remarks = %s,
                assessed_date = %s
            WHERE mark_id = %s AND teacher_id = %s
            """,
            (
                assessment_type,
                assessment_title,
                obtained_marks,
                total_marks,
                remarks or None,
                assessed_date,
                mark_id,
                tid,
            ),
        )
        conn.commit()
        flash("Marks updated successfully.", "success")
        return redirect(url_for("teacher.marks", course_id=existing["course_id"]))
    except mysql.connector.IntegrityError:
        if conn:
            conn.rollback()
        flash("Another assessment entry with the same title and type already exists for this student.", "error")
    except mysql.connector.Error as err:
        if conn:
            conn.rollback()
        flash(format_db_error(err), "error")
    finally:
        close_db(conn, cursor)

    return redirect(url_for("teacher.marks"))


@teacher_bp.route("/marks/delete/<int:mark_id>", methods=["POST"])
@teacher_required
def delete_mark(mark_id):
    tid = _teacher_id()
    course_id = parse_positive_int(request.form.get("course_id"))
    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            "DELETE FROM marks WHERE mark_id = %s AND teacher_id = %s",
            (mark_id, tid),
        )
        conn.commit()
        if cursor.rowcount > 0:
            flash("Mark entry deleted successfully.", "success")
        else:
            flash("Mark entry not found or access denied.", "error")
    except mysql.connector.Error as err:
        if conn:
            conn.rollback()
        flash(format_db_error(err), "error")
    finally:
        close_db(conn, cursor)
    return redirect(url_for("teacher.marks", course_id=course_id) if course_id else url_for("teacher.marks"))


# =============================================================================
# Teacher Profile & Password Update
# =============================================================================


@teacher_bp.route("/profile", methods=["GET", "POST"])
@teacher_required
def profile():
    tid = _teacher_id()
    teacher = None
    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)

        if request.method == "POST":
            current_pw = request.form.get("current_password", "")
            new_pw = request.form.get("new_password", "")
            confirm_pw = request.form.get("confirm_password", "")

            cursor.execute("SELECT password_hash FROM teachers WHERE teacher_id = %s", (tid,))
            row = cursor.fetchone()
            if not row or not check_password_hash(row["password_hash"] or "", current_pw):
                flash("Current password is incorrect.", "error")
            elif len(new_pw) < 6:
                flash("New password must be at least 6 characters long.", "error")
            elif new_pw != confirm_pw:
                flash("New password and confirmation do not match.", "error")
            else:
                cursor.execute(
                    "UPDATE teachers SET password_hash = %s WHERE teacher_id = %s",
                    (hash_password(new_pw), tid),
                )
                conn.commit()
                flash("Password updated successfully.", "success")

        cursor.execute(
            """
            SELECT t.teacher_id, t.full_name, t.email, t.phone, t.specialization,
                   d.department_name, d.department_code
            FROM teachers t
            INNER JOIN departments d ON t.department_id = d.department_id
            WHERE t.teacher_id = %s
            """,
            (tid,),
        )
        teacher = cursor.fetchone()
    except mysql.connector.Error as err:
        flash(format_db_error(err), "error")
    finally:
        close_db(conn, cursor)

    return render_template(
        "teacher/profile.html",
        active_page="teacher_profile",
        teacher=teacher,
    )
