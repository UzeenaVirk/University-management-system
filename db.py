import mysql.connector
from config import Config


def get_db_connection(include_database=True):
    """Create and return a new MySQL database connection."""
    kwargs = {
        "host": Config.MYSQL_HOST,
        "port": Config.MYSQL_PORT,
        "user": Config.MYSQL_USER,
        "password": Config.MYSQL_PASSWORD,
        "connection_timeout": 10,
        "charset": "utf8mb4",
        "use_unicode": True,
    }
    if include_database:
        kwargs["database"] = Config.MYSQL_DATABASE

    if Config.MYSQL_SSL_CA:
        kwargs["ssl_ca"] = Config.MYSQL_SSL_CA
        kwargs["ssl_verify_cert"] = True
    elif Config.MYSQL_SSL_REQUIRED:
        kwargs["ssl_disabled"] = False
    elif Config.MYSQL_SSL_DISABLED:
        kwargs["ssl_disabled"] = True

    return mysql.connector.connect(**kwargs)


def fetch_all_departments(cursor):
    """Fetch all departments ordered alphabetically for forms and tables."""
    cursor.execute(
        """
        SELECT department_id, department_name, department_code, head_of_department
        FROM departments
        ORDER BY department_name ASC
        """
    )
    return cursor.fetchall()
