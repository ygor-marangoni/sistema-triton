"""Safety checks shared by explicit local demonstration loaders."""
from sqlalchemy.engine import make_url


DEMO_DATABASES = frozenset({"triton_demo", "triton_integration_test"})
DEMO_EMAIL = "demo@example.com"


def validate_demo_database(app_env: str, database_url: str, current_database: str) -> str:
    if str(app_env).casefold() not in {"development", "local", "test"}:
        raise ValueError("Synthetic data is allowed only in local/development/test environments.")
    url = make_url(database_url)
    if (url.get_backend_name() != "postgresql"
            or url.host not in {"localhost", "127.0.0.1", "::1"}
            or url.database not in DEMO_DATABASES):
        raise ValueError("Use only triton_demo or triton_integration_test on loopback.")
    if current_database != url.database:
        raise ValueError("The PostgreSQL server returned a different database.")
    return str(url.database)


def select_demo_owner(db, user_model):
    """Never fall back to an arbitrary account when the demo account is absent."""
    return db.query(user_model).filter_by(email=DEMO_EMAIL).first()
