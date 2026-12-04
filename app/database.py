from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import declarative_base, sessionmaker
from app.config import settings

SQLALCHEMY_DATABASE_URL = settings.DATABASE_URL
_is_sqlite = SQLALCHEMY_DATABASE_URL.startswith("sqlite")

_engine_options = {"connect_args": {"check_same_thread": False, "timeout": 30}} if _is_sqlite else {}
engine = create_engine(SQLALCHEMY_DATABASE_URL, **_engine_options)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

Base = declarative_base()

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def ensure_schema():
    """Легка міграція для SQLite: create_all не додає колонки до наявних таблиць,
    тому нові поля (users.position/avatar_path, tickets.milestone_id) додаємо вручну
    (безпечно для повторних запусків)."""
    if not _is_sqlite:
        return
    insp = inspect(engine)
    tables = insp.get_table_names()
    with engine.begin() as conn:
        if "users" in tables:
            existing = {c["name"] for c in insp.get_columns("users")}
            if "position" not in existing:
                conn.execute(text("ALTER TABLE users ADD COLUMN position VARCHAR"))
            if "avatar_path" not in existing:
                conn.execute(text("ALTER TABLE users ADD COLUMN avatar_path VARCHAR"))
            if "theme_id" not in existing:
                conn.execute(text("ALTER TABLE users ADD COLUMN theme_id INTEGER"))
            # platform admin tool: block / soft delete / last login
            if "is_blocked" not in existing:
                conn.execute(text("ALTER TABLE users ADD COLUMN is_blocked BOOLEAN NOT NULL DEFAULT 0"))
            if "deleted_at" not in existing:
                conn.execute(text("ALTER TABLE users ADD COLUMN deleted_at DATETIME"))
            if "last_login_at" not in existing:
                conn.execute(text("ALTER TABLE users ADD COLUMN last_login_at DATETIME"))
        # platform admin tool: project status (active / archived / suspended)
        if "projects" in tables:
            project_cols = {c["name"] for c in insp.get_columns("projects")}
            if "status" not in project_cols:
                conn.execute(text("ALTER TABLE projects ADD COLUMN status VARCHAR NOT NULL DEFAULT 'active'"))
            if "status_reason" not in project_cols:
                conn.execute(text("ALTER TABLE projects ADD COLUMN status_reason TEXT"))
            if "status_changed_at" not in project_cols:
                conn.execute(text("ALTER TABLE projects ADD COLUMN status_changed_at DATETIME"))
        # Roadmap: зв'язок тікет → віха (таблиці milestones/roadmap_dependencies
        # створює create_all; нова колонка в наявній tickets — тут)
        if "tickets" in tables:
            ticket_cols = {c["name"] for c in insp.get_columns("tickets")}
            if "milestone_id" not in ticket_cols:
                conn.execute(text("ALTER TABLE tickets ADD COLUMN milestone_id INTEGER"))
        # Roadmap: таблиця milestones зі старої чернетки (color/position_x/position_y замість
        # progress/pos_x/pos_y) перебудовується під поточну модель разом з даними
        if "milestones" in tables:
            from app import schema_migrations
            from app.models import Milestone  # імпорт тут — models імпортує Base звідси
            schema_migrations.migrate_legacy_milestones(
                conn, lambda c: Milestone.__table__.create(bind=c))
            cols = {c["name"] for c in inspect(conn).get_columns("milestones")}
            if "closed_at" not in cols:
                conn.execute(text("ALTER TABLE milestones ADD COLUMN closed_at DATETIME"))
            # a milestone with status "done" always counts as closed (safe to repeat)
            conn.execute(text("UPDATE milestones SET closed_at = CURRENT_TIMESTAMP "
                              "WHERE status = 'done' AND closed_at IS NULL"))
