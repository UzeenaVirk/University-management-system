# University Management System (LMS Portal)

A full-stack **University Management System & LMS Portal** built with **HTML5, CSS3, Vanilla JavaScript, Python Flask, and MySQL**, featuring **three role-based portals** (Admin, Teacher, and Student) in a responsive Pastel Sage & Cream theme.

## Roles & Features

### 1. Admin Portal
- Dashboard with core university stats and LMS activity metrics
- Add, edit, search, and delete **Student** and **Teacher** accounts (with portal password management & auto-enrollment)
- Manage **Departments** and **Courses** (showing assigned teachers & enrolled counts)
- **Class Assignments**: assign subjects/sections to teachers, enroll students individually or bulk-enroll by department
- Manage & update **Attendance** (`Present`, `Late`, `Absent`) with teacher tracking
- Monitor overall **Assignments Log** and **Marks Overview** (course averages & grades)

### 2. Teacher LMS Portal (`/teacher/*`)
- Scoped strictly to each teacher's assigned courses and enrolled students
- **My Courses** workspace with attendance/assignment/marks shortcuts
- **My Students** roster and detailed per-student profile (attendance, assignments, grades)
- **Attendance Management**: daily bulk marking (`Present`, `Late`, `Absent`) with quick-mark buttons and inline history editing
- **Assignment Management**: create, edit, delete assignments with due dates, instructions, max marks, and optional file attachments (up to 5 MB, stored in MySQL); view Submitted, Late, Graded, Pending, and Missed students; grade with feedback and auto-sync to Marks
- **Marks & Results**: add, edit, delete Quiz, Assignment, Midterm, and Final marks with automatic percentage, letter grade, and GPA summary
- **Profile**: view details and change password

### 3. Student LMS Portal (`/student/*`)
- Self-registration (`/register`) with automatic department course enrollment
- **Dashboard** showing enrolled courses, attendance rate, pending assignments, overall average/grade, and recent teacher feedback
- **Attendance**: overall and course-wise summary + full attendance log
- **Assignments**: view instructions, download attachments, submit/update answers, URLs, or files, track status (`Pending`, `Submitted`, `Late`, `Graded`, `Missed`)
- **Marks & Results**: course summaries, GPA (4.0 scale), detailed assessment marks, and teacher feedback
- **Profile**: view details and change password

## Default Test Credentials

| Role | Login Field | Password |
| :--- | :--- | :--- |
| **Admin** | `admin` | `admin123` |
| **Teacher** | `ayesha.rahman@university.edu` | `teacher123` |
| **Student** | `ali.hassan@university.edu` | `student123` |

*(Other seeded teachers: `tariq.mahmood@university.edu`, `nadia.siddiqui@university.edu`, `kamran.malik@university.edu` — password `teacher123`. Other seeded students: `sara.khan@university.edu`, `zainab.fatima@university.edu`, `usman.ahmed@university.edu`, `hira.nawaz@university.edu`, `bilal.raza@university.edu` — password `student123`.)*

## Local Setup

1. **Prerequisites:** Python 3.10+ and MySQL Server
2. **Configure `.env`:** Copy `.env.example` to `.env` and set your MySQL credentials (`MYSQL_HOST`, `MYSQL_USER`, `MYSQL_PASSWORD`, `MYSQL_DATABASE`, `SECRET_KEY`).
3. **Install & Run:**
   ```powershell
   python -m venv venv
   .\venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   python init_db.py
   python app.py
   ```
4. Open `http://127.0.0.1:5000` in your browser.

## Production Deployment (Railway)

The project includes `Procfile`, `railway.json`, `runtime.txt`, `/health` endpoint, `ProxyFix` middleware, and automatic URL-decoded `MYSQL_URL` / `MYSQLHOST` parsing.

1. Create a **Railway** project and add a **MySQL** database service.
2. Deploy this folder (`university_management_system`) as a web service.
3. Configure environment variables:
   - `SECRET_KEY`: a strong random string
   - `FLASK_ENV`: `production`
   - `SESSION_COOKIE_SECURE`: `true`
   - `AUTO_INIT_DB`: `true`
   - `MYSQL_URL`: reference to Railway MySQL service variable `${{MySQL.MYSQL_URL}}`
4. Gunicorn starts automatically with `gunicorn app:app --bind 0.0.0.0:$PORT --workers 2 --timeout 60 --preload` and verifies health via `/health`.
