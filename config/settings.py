import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
env = os.environ.get

DEBUG = env("DEBUG") == "1"
SECRET_KEY = "dev-only" if DEBUG else os.environ["SECRET_KEY"]

# Branding and address. Every association lives at <slug>.ROOT_DOMAIN.
SITE_NAME = env("SITE_NAME", "Purok")
ROOT_DOMAIN = env("ROOT_DOMAIN", "localhost")
SITE_SCHEME = "http" if DEBUG else "https"
SITE_PORT = env("SITE_PORT", ":8000" if DEBUG else "")
CONTACT_EMAIL = env("CONTACT_EMAIL", f"hello@{ROOT_DOMAIN}")
TRIAL_DAYS = int(env("TRIAL_DAYS", "30"))

# The host Caddy uses to ask whether a subdomain may get a certificate: the container name, or this server's address if Caddy runs elsewhere.
INTERNAL_HOST = env("INTERNAL_HOST", "web")
ALLOWED_HOSTS = [ROOT_DOMAIN, f".{ROOT_DOMAIN}", INTERNAL_HOST]

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "core",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.middleware.gzip.GZipMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "core.middleware.TenantMiddleware",
]
ROOT_URLCONF = "config.urls_root"
WSGI_APPLICATION = "config.wsgi.application"
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
            ]
        },
    }
]

if env("POSTGRES_HOST"):
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "HOST": env("POSTGRES_HOST"),
            "NAME": env("POSTGRES_DB", "hoa"),
            "USER": env("POSTGRES_USER", "hoa"),
            "PASSWORD": env("POSTGRES_PASSWORD", ""),
            "CONN_MAX_AGE": 60,
        }
    }
else:
    DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": BASE_DIR / "db.sqlite3"}}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
# Shared by all gunicorn workers, so sign-in throttling counts correctly.
CACHES = {"default": {"BACKEND": "django.core.cache.backends.db.DatabaseCache", "LOCATION": "cache", "OPTIONS": {"MAX_ENTRIES": 20000}}}

AUTH_USER_MODEL = "core.User"
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": f"django.contrib.auth.password_validation.{n}"}
    for n in ("UserAttributeSimilarityValidator", "MinimumLengthValidator", "CommonPasswordValidator", "NumericPasswordValidator")
]
LOGIN_URL = "login"

LANGUAGE_CODE = "en-us"
TIME_ZONE = env("TIME_ZONE", "Asia/Manila")
USE_TZ = True

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
# Vite already puts a content hash in these names, so browsers can keep them for good.
WHITENOISE_IMMUTABLE_FILE_TEST = r"^.*/dist/assets/.+$|^.+\.[0-9a-f]{12}\..+$"
# Uploads are never served directly; core.views.file_view checks access first.
MEDIA_ROOT = Path(env("MEDIA_ROOT", BASE_DIR / "media"))
if not DEBUG:
    STORAGES = {
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
    }

EMAIL_HOST = env("EMAIL_HOST", "")
# Without a mail server only development may "send", by printing. Live, pages say that nothing was sent.
EMAIL_ON = bool(EMAIL_HOST) or DEBUG
EMAIL_BACKEND = f"django.core.mail.backends.{'smtp' if EMAIL_HOST or not DEBUG else 'console'}.EmailBackend"
EMAIL_PORT = int(env("EMAIL_PORT", "587"))
EMAIL_HOST_USER = env("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = env("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = True
EMAIL_TIMEOUT = 15
DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL", f"{SITE_NAME} <no-reply@{ROOT_DOMAIN}>")
SEMAPHORE_API_KEY = env("SEMAPHORE_API_KEY", "")  # semaphore.co, Philippine SMS gateway

# Cookies stay host-only (no *_COOKIE_DOMAIN), so one association's session never reaches another.
SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = not DEBUG
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_HSTS_SECONDS = 0 if DEBUG else 31536000
SECURE_HSTS_INCLUDE_SUBDOMAINS = not DEBUG
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": "INFO"},
}
