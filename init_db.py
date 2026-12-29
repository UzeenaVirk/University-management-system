"""Idempotent database schema creation, migration, and sample seeding script.

Safe to run repeatedly on both:
- an existing local MySQL database (adds new columns/tables without deleting data)
- a brand-new empty cloud MySQL database (creates database tables & sample users)
"""

import mysql.connector
from werkzeug.security import generate_password_hash

from config import Config
from db import get_db_connection

DEFAULT_ADMIN_HASH = (
    "pbkdf2:sha256:600000$8bPw6VbhKQTXVyKZ$"
    "22defaab57aad4c679ed9b5d1df95e1295809eac54b22c19f6d532d47174d5b5"
)
DEFAULT_TEACHER_HASH = (
    "pbkdf2:sha256:600000$O5HuczneosOhAW2q$"
    "73f7fe0178fdfb24989f9896985a37a33d4b473eb2b8057cfd0bc77739db369c"
)
DEFAULT_STUDENT_HASH = (
    "pbkdf2:sha256:600000$Ju6WIMfAoVnF8Nyx$"
    "612bf6970c8f673064bfb83c43fcb2e39557c655b58df089058e629da45e3eb5"
)


def _column_exists(cursor, table_name, column_name):
    cursor.execute(
        """
        SELECT COUNT(*)
        FROM INFORMATION_SCHEMA.COLUMNS
        WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s AND COLUMN_NAME = %s
        """,
        (Config.MYSQL_DATABASE, table_name, column_name),
    )
    return cursor.fetchone()[0] > 0


def _foreign_key_exists(cursor, table_name, constraint_name):
    cursor.execute(
        """
        SELECT COUNT(*)
        FROM INFORMATION_SCHEMA.TABLE_CONSTRAINTS
        WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s
          AND CONSTRAINT_NAME = %s AND CONSTRAINT_TYPE = 'FOREIGN KEY'
        """,
        (Config.MYSQL_DATABASE, table_name, constraint_name),
    )
    return cursor.fetchone()[0] > 0


def _ensure_database_exists():
    """Attempt to create the target database when privileges allow."""
    conn = None
    cursor = None
    try:
        conn = get_db_connection(include_database=False)
        cursor = conn.cursor()
        safe_db = Config.MYSQL_DATABASE.replace("`", "")
        cursor.execute(
            f"CREATE DATABASE IF NOT EXISTS `{safe_db}` "
            "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
        )
        conn.commit()
    except mysql.connector.Error:
        # Managed cloud DB users often cannot run CREATE DATABASE; ignore if DB already exists.
        pass
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()


def init_database(seed_sample_data=True):
    """Create missing tables/columns and optionally seed starter records."""
    _ensure_database_exists()

    conn = get_db_connection(include_database=True)
    cursor = conn.cursor()
    try:
        # 1. Core tables (idempotent)
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS admin (
                admin_id INT AUTO_INCREMENT PRIMARY KEY,
                username VARCHAR(50) NOT NULL UNIQUE,
                password_hash VARCHAR(255) NOT NULL,
                full_name VARCHAR(100) NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
            """
        )

        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS departments (
                department_id INT AUTO_INCREMENT PRIMARY KEY,
                department_name VARCHAR(100) NOT NULL UNIQUE,
                department_code VARCHAR(20) NOT NULL UNIQUE,
                head_of_department VARCHAR(100) NOT NULL
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
            """
        )

        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS students (
                student_id INT AUTO_INCREMENT PRIMARY KEY,
                full_name VARCHAR(100) NOT NULL,
                email VARCHAR(120) NOT NULL UNIQUE,
                password_hash VARCHAR(255) NULL,
                phone VARCHAR(20) NOT NULL,
                department_id INT NOT NULL,
                semester INT NOT NULL,
                enrollment_date DATE NOT NULL,
                CONSTRAINT fk_students_department
                    FOREIGN KEY (department_id) REFERENCES departments(department_id)
                    ON UPDATE CASCADE ON DELETE RESTRICT
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
            """
        )

        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS teachers (
                teacher_id INT AUTO_INCREMENT PRIMARY KEY,
                full_name VARCHAR(100) NOT NULL,
                email VARCHAR(120) NOT NULL UNIQUE,
                password_hash VARCHAR(255) NULL,
                phone VARCHAR(20) NOT NULL,
                department_id INT NOT NULL,
                specialization VARCHAR(120) NOT NULL,
                CONSTRAINT fk_teachers_department
                    FOREIGN KEY (department_id) REFERENCES departments(department_id)
                    ON UPDATE CASCADE ON DELETE RESTRICT
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
            """
        )

        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS courses (
                course_id INT AUTO_INCREMENT PRIMARY KEY,
                course_name VARCHAR(120) NOT NULL,
                course_code VARCHAR(20) NOT NULL UNIQUE,
                credit_hours INT NOT NULL,
                department_id INT NOT NULL,
                CONSTRAINT fk_courses_department
                    FOREIGN KEY (department_id) REFERENCES departments(department_id)
                    ON UPDATE CASCADE ON DELETE RESTRICT
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
            """
        )

        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS attendance (
                attendance_id INT AUTO_INCREMENT PRIMARY KEY,
                student_id INT NOT NULL,
                course_id INT NOT NULL,
                attendance_date DATE NOT NULL,
                status ENUM('Present', 'Absent', 'Late') NOT NULL,
                marked_by_teacher_id INT NULL,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
                CONSTRAINT fk_attendance_student
                    FOREIGN KEY (student_id) REFERENCES students(student_id)
                    ON UPDATE CASCADE ON DELETE CASCADE,
                CONSTRAINT fk_attendance_course
                    FOREIGN KEY (course_id) REFERENCES courses(course_id)
                    ON UPDATE CASCADE ON DELETE CASCADE,
                CONSTRAINT fk_attendance_teacher
                    FOREIGN KEY (marked_by_teacher_id) REFERENCES teachers(teacher_id)
                    ON UPDATE CASCADE ON DELETE SET NULL,
                CONSTRAINT uq_attendance_record
                    UNIQUE (student_id, course_id, attendance_date)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
            """
        )

        # 2. Safe migrations for existing pre-LMS tables
        if not _column_exists(cursor, "students", "password_hash"):
            cursor.execute(
                "ALTER TABLE students ADD COLUMN password_hash VARCHAR(255) NULL AFTER email"
            )

        if not _column_exists(cursor, "teachers", "password_hash"):
            cursor.execute(
                "ALTER TABLE teachers ADD COLUMN password_hash VARCHAR(255) NULL AFTER email"
            )

        # Upgrade attendance.status ENUM to include 'Late'
        cursor.execute(
            """
            SELECT COLUMN_TYPE
            FROM INFORMATION_SCHEMA.COLUMNS
            WHERE TABLE_SCHEMA = %s AND TABLE_NAME = 'attendance' AND COLUMN_NAME = 'status'
            """,
            (Config.MYSQL_DATABASE,),
        )
        status_col = cursor.fetchone()
        if status_col and "Late" not in str(status_col[0]):
            cursor.execute(
                "ALTER TABLE attendance MODIFY COLUMN status ENUM('Present', 'Absent', 'Late') NOT NULL"
            )

        if not _column_exists(cursor, "attendance", "marked_by_teacher_id"):
            cursor.execute(
                "ALTER TABLE attendance ADD COLUMN marked_by_teacher_id INT NULL AFTER status"
            )
        if not _column_exists(cursor, "attendance", "updated_at"):
            cursor.execute(
                "ALTER TABLE attendance ADD COLUMN updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP "
                "ON UPDATE CURRENT_TIMESTAMP AFTER marked_by_teacher_id"
            )
        if not _foreign_key_exists(cursor, "attendance", "fk_attendance_teacher"):
            cursor.execute(
                """
                ALTER TABLE attendance
                ADD CONSTRAINT fk_attendance_teacher
                FOREIGN KEY (marked_by_teacher_id) REFERENCES teachers(teacher_id)
                ON UPDATE CASCADE ON DELETE SET NULL
                """
            )

        # 3. New LMS tables
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS teacher_courses (
                assignment_map_id INT AUTO_INCREMENT PRIMARY KEY,
                teacher_id INT NOT NULL,
                course_id INT NOT NULL,
                section VARCHAR(20) NOT NULL DEFAULT 'A',
                academic_term VARCHAR(30) NOT NULL DEFAULT 'Fall 2026',
                assigned_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                CONSTRAINT fk_tc_teacher
                    FOREIGN KEY (teacher_id) REFERENCES teachers(teacher_id)
                    ON UPDATE CASCADE ON DELETE CASCADE,
                CONSTRAINT fk_tc_course
                    FOREIGN KEY (course_id) REFERENCES courses(course_id)
                    ON UPDATE CASCADE ON DELETE CASCADE,
                CONSTRAINT uq_teacher_course_section
                    UNIQUE (teacher_id, course_id, section)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
            """
        )

        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS enrollments (
                enrollment_id INT AUTO_INCREMENT PRIMARY KEY,
                student_id INT NOT NULL,
                course_id INT NOT NULL,
                section VARCHAR(20) NOT NULL DEFAULT 'A',
                enrolled_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                CONSTRAINT fk_enrollments_student
                    FOREIGN KEY (student_id) REFERENCES students(student_id)
                    ON UPDATE CASCADE ON DELETE CASCADE,
                CONSTRAINT fk_enrollments_course
                    FOREIGN KEY (course_id) REFERENCES courses(course_id)
                    ON UPDATE CASCADE ON DELETE CASCADE,
                CONSTRAINT uq_student_course
                    UNIQUE (student_id, course_id)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
            """
        )

        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS assignments (
                assignment_id INT AUTO_INCREMENT PRIMARY KEY,
                course_id INT NOT NULL,
                teacher_id INT NOT NULL,
                title VARCHAR(180) NOT NULL,
                description TEXT NOT NULL,
                instructions TEXT NULL,
                due_date DATETIME NOT NULL,
                max_marks DECIMAL(6,2) NOT NULL DEFAULT 100.00,
                attachment_name VARCHAR(255) NULL,
                attachment_mime VARCHAR(120) NULL,
                attachment_data LONGBLOB NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
                CONSTRAINT fk_assignments_course
                    FOREIGN KEY (course_id) REFERENCES courses(course_id)
                    ON UPDATE CASCADE ON DELETE CASCADE,
                CONSTRAINT fk_assignments_teacher
                    FOREIGN KEY (teacher_id) REFERENCES teachers(teacher_id)
                    ON UPDATE CASCADE ON DELETE CASCADE
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
            """
        )

        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS assignment_submissions (
                submission_id INT AUTO_INCREMENT PRIMARY KEY,
                assignment_id INT NOT NULL,
                student_id INT NOT NULL,
                submission_text TEXT NULL,
                submission_url VARCHAR(500) NULL,
                file_name VARCHAR(255) NULL,
                file_mime VARCHAR(120) NULL,
                file_data LONGBLOB NULL,
                submitted_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
                obtained_marks DECIMAL(6,2) NULL,
                feedback TEXT NULL,
                graded_by_teacher_id INT NULL,
                graded_at DATETIME NULL,
                status ENUM('Submitted', 'Late', 'Graded') NOT NULL DEFAULT 'Submitted',
                CONSTRAINT fk_submissions_assignment
                    FOREIGN KEY (assignment_id) REFERENCES assignments(assignment_id)
                    ON UPDATE CASCADE ON DELETE CASCADE,
                CONSTRAINT fk_submissions_student
                    FOREIGN KEY (student_id) REFERENCES students(student_id)
                    ON UPDATE CASCADE ON DELETE CASCADE,
                CONSTRAINT fk_submissions_teacher
                    FOREIGN KEY (graded_by_teacher_id) REFERENCES teachers(teacher_id)
                    ON UPDATE CASCADE ON DELETE SET NULL,
                CONSTRAINT uq_assignment_student
                    UNIQUE (assignment_id, student_id)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
            """
        )

        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS marks (
                mark_id INT AUTO_INCREMENT PRIMARY KEY,
                student_id INT NOT NULL,
                course_id INT NOT NULL,
                teacher_id INT NOT NULL,
                assessment_type ENUM('Quiz', 'Assignment', 'Midterm', 'Final') NOT NULL,
                assessment_title VARCHAR(150) NOT NULL,
                obtained_marks DECIMAL(6,2) NOT NULL,
                total_marks DECIMAL(6,2) NOT NULL,
                remarks TEXT NULL,
                assessed_date DATE NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
                CONSTRAINT fk_marks_student
                    FOREIGN KEY (student_id) REFERENCES students(student_id)
                    ON UPDATE CASCADE ON DELETE CASCADE,
                CONSTRAINT fk_marks_course
                    FOREIGN KEY (course_id) REFERENCES courses(course_id)
                    ON UPDATE CASCADE ON DELETE CASCADE,
                CONSTRAINT fk_marks_teacher
                    FOREIGN KEY (teacher_id) REFERENCES teachers(teacher_id)
                    ON UPDATE CASCADE ON DELETE CASCADE,
                CONSTRAINT uq_student_course_assessment
                    UNIQUE (student_id, course_id, assessment_type, assessment_title)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
            """
        )

        # 4. Ensure default Admin exists
        cursor.execute("SELECT COUNT(*) FROM admin")
        if cursor.fetchone()[0] == 0:
            cursor.execute(
                """
                INSERT INTO admin (username, password_hash, full_name)
                VALUES (%s, %s, %s)
                """,
                ("admin", DEFAULT_ADMIN_HASH, "University Administrator"),
            )

        # 5. Backfill NULL password hashes for existing teacher/student accounts
        cursor.execute(
            "UPDATE teachers SET password_hash = %s WHERE password_hash IS NULL OR password_hash = ''",
            (DEFAULT_TEACHER_HASH,),
        )
        cursor.execute(
            "UPDATE students SET password_hash = %s WHERE password_hash IS NULL OR password_hash = ''",
            (DEFAULT_STUDENT_HASH,),
        )

        if seed_sample_data:
            _seed_sample_data(cursor)

        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        cursor.close()
        conn.close()


def _seed_sample_data(cursor):
    """Populate initial demo data when tables are empty."""
    cursor.execute("SELECT COUNT(*) FROM departments")
    if cursor.fetchone()[0] == 0:
        cursor.executemany(
            """
            INSERT INTO departments (department_name, department_code, head_of_department)
            VALUES (%s, %s, %s)
            """,
            [
                ("Computer Science", "CS", "Dr. Ayesha Rahman"),
                ("Software Engineering", "SE", "Dr. Tariq Mahmood"),
                ("Business Administration", "BBA", "Prof. Nadia Siddiqui"),
                ("Electrical Engineering", "EE", "Dr. Kamran Malik"),
            ],
        )

    cursor.execute("SELECT department_code, department_id FROM departments")
    dept_map = {code: dept_id for code, dept_id in cursor.fetchall()}

    cursor.execute("SELECT COUNT(*) FROM students")
    if cursor.fetchone()[0] == 0 and all(k in dept_map for k in ("CS", "SE", "BBA", "EE")):
        cursor.executemany(
            """
            INSERT INTO students
                (full_name, email, password_hash, phone, department_id, semester, enrollment_date)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            """,
            [
                ("Ali Hassan", "ali.hassan@university.edu", DEFAULT_STUDENT_HASH, "0300-1122334", dept_map["CS"], 4, "2025-02-10"),
                ("Sara Khan", "sara.khan@university.edu", DEFAULT_STUDENT_HASH, "0301-2233445", dept_map["CS"], 2, "2026-01-15"),
                ("Zainab Fatima", "zainab.fatima@university.edu", DEFAULT_STUDENT_HASH, "0302-3344556", dept_map["SE"], 6, "2024-09-01"),
                ("Usman Ahmed", "usman.ahmed@university.edu", DEFAULT_STUDENT_HASH, "0303-4455667", dept_map["BBA"], 4, "2025-02-14"),
                ("Hira Nawaz", "hira.nawaz@university.edu", DEFAULT_STUDENT_HASH, "0304-5566778", dept_map["EE"], 2, "2026-01-20"),
                ("Bilal Raza", "bilal.raza@university.edu", DEFAULT_STUDENT_HASH, "0305-6677889", dept_map["SE"], 2, "2026-02-02"),
            ],
        )

    cursor.execute("SELECT COUNT(*) FROM teachers")
    if cursor.fetchone()[0] == 0 and all(k in dept_map for k in ("CS", "SE", "BBA", "EE")):
        cursor.executemany(
            """
            INSERT INTO teachers
                (full_name, email, password_hash, phone, department_id, specialization)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            [
                ("Dr. Ayesha Rahman", "ayesha.rahman@university.edu", DEFAULT_TEACHER_HASH, "0311-1002003", dept_map["CS"], "Artificial Intelligence & Data Science"),
                ("Dr. Tariq Mahmood", "tariq.mahmood@university.edu", DEFAULT_TEACHER_HASH, "0312-2003004", dept_map["SE"], "Software Architecture & Testing"),
                ("Prof. Nadia Siddiqui", "nadia.siddiqui@university.edu", DEFAULT_TEACHER_HASH, "0313-3004005", dept_map["BBA"], "Financial Management"),
                ("Dr. Kamran Malik", "kamran.malik@university.edu", DEFAULT_TEACHER_HASH, "0314-4005006", dept_map["EE"], "Embedded Systems & Robotics"),
            ],
        )

    cursor.execute("SELECT COUNT(*) FROM courses")
    if cursor.fetchone()[0] == 0 and all(k in dept_map for k in ("CS", "SE", "BBA", "EE")):
        cursor.executemany(
            """
            INSERT INTO courses (course_name, course_code, credit_hours, department_id)
            VALUES (%s, %s, %s, %s)
            """,
            [
                ("Database Management Systems", "CS-204", 3, dept_map["CS"]),
                ("Web Application Development", "CS-302", 3, dept_map["CS"]),
                ("Software Requirements Engineering", "SE-201", 3, dept_map["SE"]),
                ("Principles of Management", "BBA-101", 3, dept_map["BBA"]),
                ("Digital Logic Design", "EE-105", 4, dept_map["EE"]),
            ],
        )

    # Seed teacher-course assignments if empty
    cursor.execute("SELECT COUNT(*) FROM teacher_courses")
    if cursor.fetchone()[0] == 0:
        cursor.execute("SELECT email, teacher_id FROM teachers")
        t_map = {email: tid for email, tid in cursor.fetchall()}
        cursor.execute("SELECT course_code, course_id FROM courses")
        c_map = {code: cid for code, cid in cursor.fetchall()}
        pairs = [
            ("ayesha.rahman@university.edu", "CS-204", "A", "Fall 2026"),
            ("ayesha.rahman@university.edu", "CS-302", "A", "Fall 2026"),
            ("tariq.mahmood@university.edu", "SE-201", "A", "Fall 2026"),
            ("nadia.siddiqui@university.edu", "BBA-101", "A", "Fall 2026"),
            ("kamran.malik@university.edu", "EE-105", "A", "Fall 2026"),
        ]
        for t_email, c_code, section, term in pairs:
            if t_email in t_map and c_code in c_map:
                cursor.execute(
                    """
                    INSERT IGNORE INTO teacher_courses (teacher_id, course_id, section, academic_term)
                    VALUES (%s, %s, %s, %s)
                    """,
                    (t_map[t_email], c_map[c_code], section, term),
                )

    # Seed student enrollments matching department courses if empty
    cursor.execute("SELECT COUNT(*) FROM enrollments")
    if cursor.fetchone()[0] == 0:
        cursor.execute(
            """
            SELECT s.student_id, c.course_id
            FROM students s
            INNER JOIN courses c ON s.department_id = c.department_id
            """
        )
        for student_id, course_id in cursor.fetchall():
            cursor.execute(
                """
                INSERT IGNORE INTO enrollments (student_id, course_id, section)
                VALUES (%s, %s, 'A')
                """,
                (student_id, course_id),
            )

    # Seed attendance if empty
    cursor.execute("SELECT COUNT(*) FROM attendance")
    if cursor.fetchone()[0] == 0:
        cursor.execute("SELECT email, student_id FROM students")
        s_map = {email: sid for email, sid in cursor.fetchall()}
        cursor.execute("SELECT course_code, course_id FROM courses")
        c_map = {code: cid for code, cid in cursor.fetchall()}
        cursor.execute("SELECT course_id, teacher_id FROM teacher_courses")
        tc_map = {cid: tid for cid, tid in cursor.fetchall()}
        sample_att = [
            ("ali.hassan@university.edu", "CS-204", "2026-12-14", "Present"),
            ("sara.khan@university.edu", "CS-204", "2026-12-14", "Present"),
            ("zainab.fatima@university.edu", "SE-201", "2026-12-14", "Absent"),
            ("ali.hassan@university.edu", "CS-302", "2026-12-15", "Present"),
            ("sara.khan@university.edu", "CS-302", "2026-12-15", "Late"),
            ("usman.ahmed@university.edu", "BBA-101", "2026-12-15", "Present"),
            ("hira.nawaz@university.edu", "EE-105", "2026-12-16", "Absent"),
            ("bilal.raza@university.edu", "SE-201", "2026-12-16", "Present"),
        ]
        for s_email, c_code, att_date, status in sample_att:
            if s_email in s_map and c_code in c_map:
                cid = c_map[c_code]
                cursor.execute(
                    """
                    INSERT IGNORE INTO attendance
                        (student_id, course_id, attendance_date, status, marked_by_teacher_id)
                    VALUES (%s, %s, %s, %s, %s)
                    """,
                    (s_map[s_email], cid, att_date, status, tc_map.get(cid)),
                )

    # Seed assignments if empty
    cursor.execute("SELECT COUNT(*) FROM assignments")
    if cursor.fetchone()[0] == 0:
        cursor.execute("SELECT course_code, course_id FROM courses")
        c_map = {code: cid for code, cid in cursor.fetchall()}
        cursor.execute("SELECT course_id, teacher_id FROM teacher_courses")
        tc_map = {cid: tid for cid, tid in cursor.fetchall()}
        sample_assignments = [
            (
                "CS-204",
                "ER Diagram & Normalization Lab",
                "Design a normalized relational schema (up to 3NF) for a library management system.",
                "Submit a clear PDF or text summary detailing entities, keys, and normalization steps.",
                "2026-12-30 23:59:00",
                20.00,
            ),
            (
                "CS-302",
                "Responsive Portfolio Landing Page",
                "Build a mobile-friendly landing page using semantic HTML5 and CSS Grid/Flexbox.",
                "Include a link to your hosted demo or paste your HTML/CSS summary.",
                "2026-12-20 23:59:00",
                25.00,
            ),
            (
                "SE-201",
                "SRS Document Draft",
                "Prepare functional and non-functional requirements for an online clinic appointment app.",
                "Follow the IEEE 830 outline with at least 8 functional requirements.",
                "2026-12-28 23:59:00",
                30.00,
            ),
        ]
        created_assignments = {}
        for c_code, title, desc, instr, due, max_m in sample_assignments:
            cid = c_map.get(c_code)
            tid = tc_map.get(cid)
            if cid and tid:
                cursor.execute(
                    """
                    INSERT INTO assignments
                        (course_id, teacher_id, title, description, instructions, due_date, max_marks)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """,
                    (cid, tid, title, desc, instr, due, max_m),
                )
                created_assignments[title] = (cursor.lastrowid, tid)

        cursor.execute("SELECT email, student_id FROM students")
        s_map = {email: sid for email, sid in cursor.fetchall()}
        if "ER Diagram & Normalization Lab" in created_assignments and "ali.hassan@university.edu" in s_map:
            aid, tid = created_assignments["ER Diagram & Normalization Lab"]
            cursor.execute(
                """
                INSERT IGNORE INTO assignment_submissions
                    (assignment_id, student_id, submission_text, submission_url, status,
                     obtained_marks, feedback, graded_by_teacher_id, graded_at)
                VALUES (%s, %s, %s, %s, 'Graded', 18.50, %s, %s, '2026-12-18 14:30:00')
                """,
                (
                    aid,
                    s_map["ali.hassan@university.edu"],
                    "Completed ER diagram covering Books, Members, Loans, and Authors normalized cleanly to 3NF.",
                    "https://github.com/example/db-lab1",
                    "Well-structured schema and accurate cardinality. Minor improvement needed in index notes.",
                    tid,
                ),
            )
        if "Responsive Portfolio Landing Page" in created_assignments and "ali.hassan@university.edu" in s_map:
            aid, _ = created_assignments["Responsive Portfolio Landing Page"]
            cursor.execute(
                """
                INSERT IGNORE INTO assignment_submissions
                    (assignment_id, student_id, submission_text, submission_url, status)
                VALUES (%s, %s, %s, %s, 'Submitted')
                """,
                (
                    aid,
                    s_map["ali.hassan@university.edu"],
                    "Built responsive landing page with CSS Grid and accessible navigation bar.",
                    "https://example.com/portfolio",
                ),
            )

    # Seed marks if empty
    cursor.execute("SELECT COUNT(*) FROM marks")
    if cursor.fetchone()[0] == 0:
        cursor.execute("SELECT email, student_id FROM students")
        s_map = {email: sid for email, sid in cursor.fetchall()}
        cursor.execute("SELECT course_code, course_id FROM courses")
        c_map = {code: cid for code, cid in cursor.fetchall()}
        cursor.execute("SELECT course_id, teacher_id FROM teacher_courses")
        tc_map = {cid: tid for cid, tid in cursor.fetchall()}
        sample_marks = [
            ("ali.hassan@university.edu", "CS-204", "Quiz", "Quiz 1 - SQL Basics", 9.00, 10.00, "Strong understanding of JOIN queries.", "2026-12-05"),
            ("ali.hassan@university.edu", "CS-204", "Assignment", "ER Diagram & Normalization Lab", 18.50, 20.00, "Well-structured schema.", "2026-12-18"),
            ("ali.hassan@university.edu", "CS-204", "Midterm", "Midterm Examination", 26.00, 30.00, "Very good analytical answers.", "2026-12-10"),
            ("sara.khan@university.edu", "CS-204", "Quiz", "Quiz 1 - SQL Basics", 8.00, 10.00, "Good work, review LEFT JOIN.", "2026-12-05"),
            ("sara.khan@university.edu", "CS-204", "Midterm", "Midterm Examination", 23.50, 30.00, "Solid performance overall.", "2026-12-10"),
            ("zainab.fatima@university.edu", "SE-201", "Quiz", "Quiz 1 - Requirement Types", 8.50, 10.00, "Clear distinctions.", "2026-12-08"),
        ]
        for s_email, c_code, a_type, a_title, obt, tot, remarks, a_date in sample_marks:
            sid = s_map.get(s_email)
            cid = c_map.get(c_code)
            tid = tc_map.get(cid)
            if sid and cid and tid:
                cursor.execute(
                    """
                    INSERT IGNORE INTO marks
                        (student_id, course_id, teacher_id, assessment_type, assessment_title,
                         obtained_marks, total_marks, remarks, assessed_date)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (sid, cid, tid, a_type, a_title, obt, tot, remarks, a_date),
                )


def hash_password(raw_password):
    """Consistent portable PBKDF2 hashing helper."""
    return generate_password_hash(raw_password, method="pbkdf2:sha256:600000")


if __name__ == "__main__":
    print(f"Initializing database '{Config.MYSQL_DATABASE}' on {Config.MYSQL_HOST}:{Config.MYSQL_PORT}...")
    init_database(seed_sample_data=True)
    print("Database schema and sample data are ready.")
