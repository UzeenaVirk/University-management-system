import os
from urllib.parse import unquote, urlparse


def load_env_file(filepath=".env"):
    """Load key=value pairs from a local .env file if it exists."""
    env_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), filepath)
    if not os.path.exists(env_path):
        return
    with open(env_path, "r", encoding="utf-8") as env_file:
        for line in env_file:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = value


load_env_file()


def _parse_mysql_url(url_value):
    """Parse a mysql:// or mysql+mysqlconnector:// URL into connection fields."""
    if not url_value:
        return {}
    normalized = url_value.replace("mysql+mysqlconnector://", "mysql://").replace(
        "mysql+pymysql://", "mysql://"
    )
    parsed = urlparse(normalized)
    if not parsed.hostname:
        return {}
    db_name = unquote((parsed.path or "").lstrip("/"))
    return {
        "host": parsed.hostname,
        "port": parsed.port or 3306,
        "user": unquote(parsed.username) if parsed.username else "root",
        "password": unquote(parsed.password) if parsed.password is not None else "",
        "database": db_name or "university_management",
    }


def _env_bool(name, default=False):
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


_mysql_url_cfg = _parse_mysql_url(
    os.environ.get("MYSQL_URL")
    or os.environ.get("MYSQL_PUBLIC_URL")
    or os.environ.get("DATABASE_URL")
    or ""
)

_is_production = (
    os.environ.get("FLASK_ENV", "").strip().lower() == "production"
    or os.environ.get("APP_ENV", "").strip().lower() == "production"
    or bool(os.environ.get("RAILWAY_ENVIRONMENT"))
    or bool(os.environ.get("RENDER"))
)


class Config:
    """Application and MySQL database configuration for local and production hosts."""

    SECRET_KEY = os.environ.get("SECRET_KEY", "ums-pastel-sage-secret-key-2026")
    IS_PRODUCTION = _is_production
    DEBUG = _env_bool("FLASK_DEBUG", default=not _is_production)

    # Support MYSQL_URL/DATABASE_URL, Railway MYSQLHOST vars, and local MYSQL_HOST vars
    MYSQL_HOST = (
        _mysql_url_cfg.get("host")
        or os.environ.get("MYSQLHOST")
        or os.environ.get("MYSQL_HOST")
        or "localhost"
    )
    MYSQL_PORT = int(
        _mysql_url_cfg.get("port")
        or os.environ.get("MYSQLPORT")
        or os.environ.get("MYSQL_PORT")
        or 3306
    )
    MYSQL_USER = (
        _mysql_url_cfg.get("user")
        or os.environ.get("MYSQLUSER")
        or os.environ.get("MYSQL_USER")
        or "root"
    )
    MYSQL_PASSWORD = (
        _mysql_url_cfg.get("password")
        if _mysql_url_cfg.get("password") is not None and _mysql_url_cfg.get("host")
        else (os.environ.get("MYSQLPASSWORD") or os.environ.get("MYSQL_PASSWORD") or "")
    )
    MYSQL_DATABASE = (
        _mysql_url_cfg.get("database")
        or os.environ.get("MYSQLDATABASE")
        or os.environ.get("MYSQL_DATABASE")
        or "university_management"
    )

    # Optional SSL settings for managed cloud MySQL (e.g. Aiven, TiDB Cloud, PlanetScale)
    MYSQL_SSL_CA = os.environ.get("MYSQL_SSL_CA", "").strip()
    MYSQL_SSL_DISABLED = _env_bool("MYSQL_SSL_DISABLED", default=False)
    MYSQL_SSL_REQUIRED = _env_bool("MYSQL_SSL_REQUIRED", default=False)

    # Secure session cookie defaults
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = _env_bool("SESSION_COOKIE_SECURE", default=_is_production)

    # Limit uploaded assignment/submission file size to 5 MB (stored safely in MySQL)
    MAX_CONTENT_LENGTH = int(os.environ.get("MAX_UPLOAD_BYTES", 5 * 1024 * 1024))
    ALLOWED_UPLOAD_EXTENSIONS = {
        "pdf",
        "doc",
        "docx",
        "ppt",
        "pptx",
        "xls",
        "xlsx",
        "txt",
        "csv",
        "zip",
        "png",
        "jpg",
        "jpeg",
        "py",
        "java",
        "c",
        "cpp",
        "html",
        "css",
        "js",
    }

    # Automatically run idempotent schema migrations on startup
    AUTO_INIT_DB = _env_bool("AUTO_INIT_DB", default=True)
