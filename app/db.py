import logging

from sqlalchemy import inspect, text
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from app.config import settings

logger = logging.getLogger(__name__)


class Base(DeclarativeBase):
    pass


def normalize_db_url(url: str) -> str:
    if url.startswith("postgres://"):
        return url.replace("postgres://", "postgresql+asyncpg://", 1)

    if url.startswith("postgresql://"):
        return url.replace("postgresql://", "postgresql+asyncpg://", 1)

    return url


engine = create_async_engine(
    normalize_db_url(settings.database_url),
    pool_pre_ping=True,
    pool_recycle=1800,
)

Session = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
)

# Obsolete columns left in databases from older releases (Gem). They are
# NOT NULL without a default, which would break every INSERT, so they get
# a default. They are no longer used.
LEGACY_UNUSED_COLUMNS = (
    ("novix_users", "gem_balance"),
    ("novix_products", "price_gem"),
    ("novix_orders", "amount_gem"),
)


def _default_clause(column, dialect) -> str:
    default = column.server_default

    if default is None:
        return ""

    arg = getattr(default, "arg", None)

    if arg is None:
        return ""

    if isinstance(arg, str):
        escaped = arg.replace("'", "''")
        return f" DEFAULT '{escaped}'"

    try:
        compiled = arg.compile(
            dialect=dialect,
            compile_kwargs={"literal_binds": True},
        )
    except Exception:
        return ""

    return f" DEFAULT {compiled}"


def _update_schema(conn):
    """Bring an existing database up to date without losing any data.

    create_all() only creates missing tables, so databases made by an
    older release need the new columns (and their indexes) added here.
    """
    inspector = inspect(conn)
    dialect = conn.dialect
    quote = dialect.identifier_preparer.quote
    existing = set(inspector.get_table_names())
    is_postgres = dialect.name == "postgresql"
    can_index = dialect.name in ("postgresql", "sqlite")

    for table in Base.metadata.sorted_tables:
        if table.name not in existing:
            continue

        present = {c["name"] for c in inspector.get_columns(table.name)}

        for column in table.columns:
            if column.name in present:
                continue

            default = _default_clause(column, dialect)
            not_null = " NOT NULL" if default and not column.nullable else ""
            if_not_exists = "IF NOT EXISTS " if is_postgres else ""

            ddl = (
                f"ALTER TABLE {quote(table.name)} "
                f"ADD COLUMN {if_not_exists}{quote(column.name)} "
                f"{column.type.compile(dialect=dialect)}{default}{not_null}"
            )
            logger.info("Schema update: %s", ddl)
            conn.execute(text(ddl))

            if column.index and can_index:
                index_name = f"ix_{table.name}_{column.name}"
                conn.execute(
                    text(
                        f"CREATE INDEX IF NOT EXISTS {quote(index_name)} "
                        f"ON {quote(table.name)} ({quote(column.name)})"
                    )
                )

    if dialect.name in ("postgresql", "mysql", "mariadb"):
        for table_name, column_name in LEGACY_UNUSED_COLUMNS:
            if table_name not in existing:
                continue

            names = {c["name"] for c in inspector.get_columns(table_name)}

            if column_name in names:
                conn.execute(
                    text(
                        f"ALTER TABLE {quote(table_name)} "
                        f"ALTER COLUMN {quote(column_name)} SET DEFAULT 0"
                    )
                )


async def init_db():
    from app import models  # noqa: F401

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await conn.run_sync(_update_schema)


async def close_db():
    await engine.dispose()