import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from django.core.management.utils import get_random_secret_key

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_ROOT = Path(os.environ.get("FILESYSTEM_DATA", BASE_DIR / ".data" / "files"))
MAX_UPLOAD_BYTES = int(os.environ.get("FILESYSTEM_MAX_UPLOAD_BYTES") or 8 * 1024**3)
STAGING_BUDGET_BYTES = int(os.environ.get("FILESYSTEM_STAGING_BUDGET_BYTES") or 24 * 1024**3)
FILE_CACHE_BYTES = int(os.environ.get("FILESYSTEM_FILE_CACHE_BYTES") or 32 * 1024**2)
FILE_CACHE_MAX_FILE_BYTES = int(os.environ.get("FILESYSTEM_FILE_CACHE_MAX_FILE_BYTES") or 512 * 1024)
S3_BUCKET = os.environ.get("FILESYSTEM_S3_BUCKET", "")
S3_PREFIX = os.environ.get("FILESYSTEM_S3_PREFIX") or "grand-charter/blobs"
S3_ENDPOINT_URL = os.environ.get("FILESYSTEM_S3_ENDPOINT_URL") or None
S3_PUBLIC_ENDPOINT_URL = os.environ.get("FILESYSTEM_S3_PUBLIC_ENDPOINT_URL") or S3_ENDPOINT_URL
S3_MULTIPART_MIN_BYTES = int(os.environ.get("FILESYSTEM_S3_MULTIPART_MIN_BYTES") or 64 * 1024**2)
S3_DIRECT_DOWNLOADS = os.environ.get("FILESYSTEM_S3_DIRECT_DOWNLOADS") == "1"
BACKGROUND_ARCHIVES = os.environ.get("FILESYSTEM_BACKGROUND_ARCHIVES") == "1"
ARCHIVE_MAX_BYTES = int(os.environ.get("FILESYSTEM_ARCHIVE_MAX_BYTES") or 8 * 1024**3)
STORAGE_METRICS_LOG_SECONDS = int(os.environ.get("FILESYSTEM_STORAGE_METRICS_LOG_SECONDS") or 0)
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"storage_metrics": {"class": "logging.StreamHandler"}},
    "loggers": {"workspace.storage_metrics": {"handlers": ["storage_metrics"], "level": "INFO", "propagate": False}},
}


def volume_secret():
    key = DATA_ROOT / ".django-secret"
    if not key.exists():
        DATA_ROOT.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(mode="w", dir=DATA_ROOT) as temporary:
            temporary.write(get_random_secret_key())
            temporary.flush()
            os.fsync(temporary.fileno())
            try:
                os.link(temporary.name, key)
            except FileExistsError:
                pass
    return key.read_text()


SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY") or volume_secret()
DEBUG = os.environ.get("DJANGO_DEBUG", "0") == "1"
ALLOWED_HOSTS = os.environ.get("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1,web,testserver").split(",")
ROOT_URLCONF = "filesystem.urls"
WSGI_APPLICATION = "filesystem.wsgi.application"
INSTALLED_APPS = [
    "django.contrib.auth", "django.contrib.contenttypes", "django.contrib.sessions",
    "django.contrib.staticfiles", "django.contrib.postgres", "workspace",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "APP_DIRS": True,
    "OPTIONS": {"context_processors": ["django.template.context_processors.request", "django.contrib.auth.context_processors.auth"]},
}]
if os.environ.get("POSTGRES_HOST"):
    DATABASES = {"default": {
        "ENGINE": "django.db.backends.postgresql",
        "HOST": os.environ["POSTGRES_HOST"],
        "PORT": os.environ.get("POSTGRES_PORT", "5432"),
        "NAME": os.environ.get("POSTGRES_DB", "filesystem"),
        "USER": os.environ.get("POSTGRES_USER", "filesystem"),
        "PASSWORD": os.environ.get("POSTGRES_PASSWORD", "local-filesystem"),
    }}
else:
    DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3",
                             "NAME": os.environ.get("FILESYSTEM_DEV_DB", BASE_DIR / ".data" / "db.sqlite3")}}
STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
LOGIN_URL = "/login/"
LOGIN_REDIRECT_URL = "/"
LOGOUT_REDIRECT_URL = "/login/"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
USE_TZ = True
SECURE_REFERRER_POLICY = "same-origin"
COLLABORA_PUBLIC_URL = os.environ.get("COLLABORA_PUBLIC_URL", "http://localhost:9980")
COLLABORA_INTERNAL_URL = os.environ.get("COLLABORA_INTERNAL_URL", "http://collabora:9980")
WOPI_BASE_URL = os.environ.get("WOPI_BASE_URL", "http://web:8000")
