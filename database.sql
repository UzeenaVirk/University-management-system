-- =============================================================================
-- University Management System (LMS Portal) - MySQL Database Schema & Seed Data
-- =============================================================================

CREATE DATABASE IF NOT EXISTS university_management
    CHARACTER SET utf8mb4
    COLLATE utf8mb4_unicode_ci;

USE university_management;

-- -----------------------------------------------------------------------------
-- 1. Admin Table
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS admin (
    admin_id INT AUTO_INCREMENT PRIMARY KEY,
    username VARCHAR(50) NOT NULL UNIQUE,
    password_hash VARCHAR(255) NOT NULL,
    full_name VARCHAR(100) NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- -----------------------------------------------------------------------------
-- 2. Departments Table
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS departments (
    department_id INT AUTO_INCREMENT PRIMARY KEY,
    department_name VARCHAR(100) NOT NULL UNIQUE,
    department_code VARCHAR(20) NOT NULL UNIQUE,
    head_of_department VARCHAR(100) NOT NULL
);

-- -----------------------------------------------------------------------------
-- 3. Students Table (Enhanced with password_hash for Student Portal Login)
-- -----------------------------------------------------------------------------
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
        ON UPDATE CASCADE
        ON DELETE RESTRICT
);

-- -----------------------------------------------------------------------------
-- 4. Teachers Table (Enhanced with password_hash for Teacher Portal Login)
-- -----------------------------------------------------------------------------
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
        ON UPDATE CASCADE
        ON DELETE RESTRICT
);

-- -----------------------------------------------------------------------------
-- 5. Courses Table
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS courses (
    course_id INT AUTO_INCREMENT PRIMARY KEY,
    course_name VARCHAR(120) NOT NULL,
    course_code VARCHAR(20) NOT NULL UNIQUE,
    credit_hours INT NOT NULL,
    department_id INT NOT NULL,
    CONSTRAINT fk_courses_department
        FOREIGN KEY (department_id) REFERENCES departments(department_id)
        ON UPDATE CASCADE
        ON DELETE RESTRICT
);

-- -----------------------------------------------------------------------------
-- 6. Teacher-Course Assignments Table (Admin assigns subjects/classes)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS teacher_courses (
    assignment_map_id INT AUTO_INCREMENT PRIMARY KEY,
    teacher_id INT NOT NULL,
    course_id INT NOT NULL,
    section VARCHAR(20) NOT NULL DEFAULT 'A',
    academic_term VARCHAR(30) NOT NULL DEFAULT 'Fall 2026',
    assigned_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fk_tc_teacher
        FOREIGN KEY (teacher_id) REFERENCES teachers(teacher_id)
        ON UPDATE CASCADE
        ON DELETE CASCADE,
    CONSTRAINT fk_tc_course
        FOREIGN KEY (course_id) REFERENCES courses(course_id)
        ON UPDATE CASCADE
        ON DELETE CASCADE,
    CONSTRAINT uq_teacher_course_section
        UNIQUE (teacher_id, course_id, section)
);

-- -----------------------------------------------------------------------------
-- 7. Student Course Enrollments Table
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS enrollments (
    enrollment_id INT AUTO_INCREMENT PRIMARY KEY,
    student_id INT NOT NULL,
    course_id INT NOT NULL,
    section VARCHAR(20) NOT NULL DEFAULT 'A',
    enrolled_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fk_enrollments_student
        FOREIGN KEY (student_id) REFERENCES students(student_id)
        ON UPDATE CASCADE
        ON DELETE CASCADE,
    CONSTRAINT fk_enrollments_course
        FOREIGN KEY (course_id) REFERENCES courses(course_id)
        ON UPDATE CASCADE
        ON DELETE CASCADE,
    CONSTRAINT uq_student_course
        UNIQUE (student_id, course_id)
);

-- -----------------------------------------------------------------------------
-- 8. Attendance Table (Supports Present, Absent, Late + teacher tracking)
-- -----------------------------------------------------------------------------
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
        ON UPDATE CASCADE
        ON DELETE CASCADE,
    CONSTRAINT fk_attendance_course
        FOREIGN KEY (course_id) REFERENCES courses(course_id)
        ON UPDATE CASCADE
        ON DELETE CASCADE,
    CONSTRAINT fk_attendance_teacher
        FOREIGN KEY (marked_by_teacher_id) REFERENCES teachers(teacher_id)
        ON UPDATE CASCADE
        ON DELETE SET NULL,
    CONSTRAINT uq_attendance_record
        UNIQUE (student_id, course_id, attendance_date)
);

-- -----------------------------------------------------------------------------
-- 9. Assignments Table
-- -----------------------------------------------------------------------------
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
        ON UPDATE CASCADE
        ON DELETE CASCADE,
    CONSTRAINT fk_assignments_teacher
        FOREIGN KEY (teacher_id) REFERENCES teachers(teacher_id)
        ON UPDATE CASCADE
        ON DELETE CASCADE
);

-- -----------------------------------------------------------------------------
-- 10. Assignment Submissions Table
-- -----------------------------------------------------------------------------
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
        ON UPDATE CASCADE
        ON DELETE CASCADE,
    CONSTRAINT fk_submissions_student
        FOREIGN KEY (student_id) REFERENCES students(student_id)
        ON UPDATE CASCADE
        ON DELETE CASCADE,
    CONSTRAINT fk_submissions_teacher
        FOREIGN KEY (graded_by_teacher_id) REFERENCES teachers(teacher_id)
        ON UPDATE CASCADE
        ON DELETE SET NULL,
    CONSTRAINT uq_assignment_student
        UNIQUE (assignment_id, student_id)
);

-- -----------------------------------------------------------------------------
-- 11. Marks / Assessments Table (Quiz, Assignment, Midterm, Final)
-- -----------------------------------------------------------------------------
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
        ON UPDATE CASCADE
        ON DELETE CASCADE,
    CONSTRAINT fk_marks_course
        FOREIGN KEY (course_id) REFERENCES courses(course_id)
        ON UPDATE CASCADE
        ON DELETE CASCADE,
    CONSTRAINT fk_marks_teacher
        FOREIGN KEY (teacher_id) REFERENCES teachers(teacher_id)
        ON UPDATE CASCADE
        ON DELETE CASCADE,
    CONSTRAINT uq_student_course_assessment
        UNIQUE (student_id, course_id, assessment_type, assessment_title)
);

-- =============================================================================
-- Sample Data for Testing
-- =============================================================================

-- Default Admin Account (admin / admin123)
INSERT INTO admin (username, password_hash, full_name)
VALUES (
    'admin',
    'pbkdf2:sha256:600000$8bPw6VbhKQTXVyKZ$22defaab57aad4c679ed9b5d1df95e1295809eac54b22c19f6d532d47174d5b5',
    'University Administrator'
)
ON DUPLICATE KEY UPDATE username = VALUES(username);

-- Sample Departments
INSERT INTO departments (department_name, department_code, head_of_department) VALUES
('Computer Science', 'CS', 'Dr. Ayesha Rahman'),
('Software Engineering', 'SE', 'Dr. Tariq Mahmood'),
('Business Administration', 'BBA', 'Prof. Nadia Siddiqui'),
('Electrical Engineering', 'EE', 'Dr. Kamran Malik')
ON DUPLICATE KEY UPDATE department_name = VALUES(department_name);

-- Sample Students (Default password: student123)
INSERT INTO students (full_name, email, password_hash, phone, department_id, semester, enrollment_date) VALUES
('Ali Hassan', 'ali.hassan@university.edu', 'pbkdf2:sha256:600000$Ju6WIMfAoVnF8Nyx$612bf6970c8f673064bfb83c43fcb2e39557c655b58df089058e629da45e3eb5', '0300-1122334', 1, 4, '2025-02-10'),
('Sara Khan', 'sara.khan@university.edu', 'pbkdf2:sha256:600000$Ju6WIMfAoVnF8Nyx$612bf6970c8f673064bfb83c43fcb2e39557c655b58df089058e629da45e3eb5', '0301-2233445', 1, 2, '2026-01-15'),
('Zainab Fatima', 'zainab.fatima@university.edu', 'pbkdf2:sha256:600000$Ju6WIMfAoVnF8Nyx$612bf6970c8f673064bfb83c43fcb2e39557c655b58df089058e629da45e3eb5', '0302-3344556', 2, 6, '2024-09-01'),
('Usman Ahmed', 'usman.ahmed@university.edu', 'pbkdf2:sha256:600000$Ju6WIMfAoVnF8Nyx$612bf6970c8f673064bfb83c43fcb2e39557c655b58df089058e629da45e3eb5', '0303-4455667', 3, 4, '2025-02-14'),
('Hira Nawaz', 'hira.nawaz@university.edu', 'pbkdf2:sha256:600000$Ju6WIMfAoVnF8Nyx$612bf6970c8f673064bfb83c43fcb2e39557c655b58df089058e629da45e3eb5', '0304-5566778', 4, 2, '2026-01-20'),
('Bilal Raza', 'bilal.raza@university.edu', 'pbkdf2:sha256:600000$Ju6WIMfAoVnF8Nyx$612bf6970c8f673064bfb83c43fcb2e39557c655b58df089058e629da45e3eb5', '0305-6677889', 2, 2, '2026-02-02')
ON DUPLICATE KEY UPDATE email = VALUES(email);

-- Sample Teachers (Default password: teacher123)
INSERT INTO teachers (full_name, email, password_hash, phone, department_id, specialization) VALUES
('Dr. Ayesha Rahman', 'ayesha.rahman@university.edu', 'pbkdf2:sha256:600000$O5HuczneosOhAW2q$73f7fe0178fdfb24989f9896985a37a33d4b473eb2b8057cfd0bc77739db369c', '0311-1002003', 1, 'Artificial Intelligence & Data Science'),
('Dr. Tariq Mahmood', 'tariq.mahmood@university.edu', 'pbkdf2:sha256:600000$O5HuczneosOhAW2q$73f7fe0178fdfb24989f9896985a37a33d4b473eb2b8057cfd0bc77739db369c', '0312-2003004', 2, 'Software Architecture & Testing'),
('Prof. Nadia Siddiqui', 'nadia.siddiqui@university.edu', 'pbkdf2:sha256:600000$O5HuczneosOhAW2q$73f7fe0178fdfb24989f9896985a37a33d4b473eb2b8057cfd0bc77739db369c', '0313-3004005', 3, 'Financial Management'),
('Dr. Kamran Malik', 'kamran.malik@university.edu', 'pbkdf2:sha256:600000$O5HuczneosOhAW2q$73f7fe0178fdfb24989f9896985a37a33d4b473eb2b8057cfd0bc77739db369c', '0314-4005006', 4, 'Embedded Systems & Robotics')
ON DUPLICATE KEY UPDATE email = VALUES(email);

-- Sample Courses
INSERT INTO courses (course_name, course_code, credit_hours, department_id) VALUES
('Database Management Systems', 'CS-204', 3, 1),
('Web Application Development', 'CS-302', 3, 1),
('Software Requirements Engineering', 'SE-201', 3, 2),
('Principles of Management', 'BBA-101', 3, 3),
('Digital Logic Design', 'EE-105', 4, 4)
ON DUPLICATE KEY UPDATE course_code = VALUES(course_code);

-- Assign Teachers to Courses
INSERT INTO teacher_courses (teacher_id, course_id, section, academic_term) VALUES
(1, 1, 'A', 'Fall 2026'),
(1, 2, 'A', 'Fall 2026'),
(2, 3, 'A', 'Fall 2026'),
(3, 4, 'A', 'Fall 2026'),
(4, 5, 'A', 'Fall 2026')
ON DUPLICATE KEY UPDATE academic_term = VALUES(academic_term);

-- Enroll Students in Courses
INSERT INTO enrollments (student_id, course_id, section) VALUES
(1, 1, 'A'),
(1, 2, 'A'),
(2, 1, 'A'),
(2, 2, 'A'),
(3, 3, 'A'),
(6, 3, 'A'),
(4, 4, 'A'),
(5, 5, 'A')
ON DUPLICATE KEY UPDATE section = VALUES(section);

-- Sample Attendance Records
INSERT INTO attendance (student_id, course_id, attendance_date, status, marked_by_teacher_id) VALUES
(1, 1, '2026-12-14', 'Present', 1),
(2, 1, '2026-12-14', 'Present', 1),
(3, 3, '2026-12-14', 'Absent', 2),
(1, 2, '2026-12-15', 'Present', 1),
(2, 2, '2026-12-15', 'Late', 1),
(4, 4, '2026-12-15', 'Present', 3),
(5, 5, '2026-12-16', 'Absent', 4),
(6, 3, '2026-12-16', 'Present', 2)
ON DUPLICATE KEY UPDATE status = VALUES(status);

-- Sample Assignments
INSERT INTO assignments (assignment_id, course_id, teacher_id, title, description, instructions, due_date, max_marks) VALUES
(1, 1, 1, 'ER Diagram & Normalization Lab', 'Design a normalized relational schema (up to 3NF) for a library management system.', 'Submit a clear PDF or text summary detailing entities, primary/foreign keys, and normalization steps.', '2026-12-30 23:59:00', 20.00),
(2, 2, 1, 'Responsive Portfolio Landing Page', 'Build a mobile-friendly landing page using semantic HTML5 and CSS Grid/Flexbox.', 'Include a link to your hosted demo or paste your HTML/CSS source summary.', '2026-12-20 23:59:00', 25.00),
(3, 3, 2, 'SRS Document Draft', 'Prepare functional and non-functional requirements for an online clinic appointment app.', 'Follow the IEEE 830 outline with at least 8 functional requirements.', '2026-12-28 23:59:00', 30.00)
ON DUPLICATE KEY UPDATE title = VALUES(title);

-- Sample Submissions
INSERT INTO assignment_submissions (assignment_id, student_id, submission_text, submission_url, status, obtained_marks, feedback, graded_by_teacher_id, graded_at) VALUES
(1, 1, 'Completed ER diagram covering Books, Members, Loans, and Authors normalized cleanly to 3NF.', 'https://github.com/example/db-lab1', 'Graded', 18.50, 'Well-structured schema and accurate cardinality. Minor improvement needed in index notes.', 1, '2026-12-18 14:30:00'),
(2, 1, 'Built responsive landing page with CSS Grid and accessible navigation bar.', 'https://example.com/portfolio', 'Submitted', NULL, NULL, NULL, NULL)
ON DUPLICATE KEY UPDATE status = VALUES(status);

-- Sample Marks
INSERT INTO marks (student_id, course_id, teacher_id, assessment_type, assessment_title, obtained_marks, total_marks, remarks, assessed_date) VALUES
(1, 1, 1, 'Quiz', 'Quiz 1 - SQL Basics', 9.00, 10.00, 'Strong understanding of JOIN queries.', '2026-12-05'),
(1, 1, 1, 'Assignment', 'ER Diagram & Normalization Lab', 18.50, 20.00, 'Well-structured schema.', '2026-12-18'),
(1, 1, 1, 'Midterm', 'Midterm Examination', 26.00, 30.00, 'Very good analytical answers.', '2026-12-10'),
(2, 1, 1, 'Quiz', 'Quiz 1 - SQL Basics', 8.00, 10.00, 'Good work, review LEFT JOIN.', '2026-12-05'),
(2, 1, 1, 'Midterm', 'Midterm Examination', 23.50, 30.00, 'Solid performance overall.', '2026-12-10'),
(3, 3, 2, 'Quiz', 'Quiz 1 - Requirement Types', 8.50, 10.00, 'Clear distinctions.', '2026-12-08')
ON DUPLICATE KEY UPDATE obtained_marks = VALUES(obtained_marks);
