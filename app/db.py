import logging

from sqlalchemy import inspect, text
from sqlalchemy.ext.asyncio import (
    create_async_engine,
    async_sessionmaker,
    AsyncSession,
)
from sqlalchemy.orm import DeclarativeBase

from app.config import settings

logger = logging.getLogger(__name__)


class Base(DeclarativeBase):
    pass


engine = create_async_engine(
    settings.database_url,
    pool_pre_ping=True,
    pool_recycle=1800,
)


Session = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


# Old Gem columns. They are no longer part of the models, but on an
# existing database they are NOT NULL without a default, which would make
# every INSERT fail. We give them a default so the bot (and any old web
# panel still reading them) keeps working. app.migrate --drop-gem removes
# them for good.
LEGACY_GEM_COLUMNS = (
    ("novix_users", "gem_balance"),
    ("novix_products", "price_gem"),
    ("novix_orders", "amount_gem"),
)


def _add_missing_columns(conn):
    """Add columns that the models have but the database does not.

    create_all() only creates missing tables, so databases created by the
    previous version of the bot need this to get the new columns.
    """
    from app.models import Base as ModelsBase  # noqa: F401

    inspector = inspect(conn)
    dialect = conn.dialect
    quote = dialect.identifier_preparer.quote
    existing_tables = set(inspector.get_table_names())

    for table in Base.metadata.sorted_tables:
        if table.name not in existing_tables:
            continue

        present = {c["name"] for c in inspector.get_columns(table.name)}

        for column in table.columns:
            if column.name in present:
                continue

            ddl = (
                f"ALTER TABLE {quote(table.name)} "
                f"ADD COLUMN {quote(column.name)} "
                f"{column.type.compile(dialect=dialect)}"
            )
            logger.info("Schema update: %s", ddl)
            conn.execute(text(ddl))

    if dialect.name in ("postgresql", "mysql", "mariadb"):
        for table_name, column_name in LEGACY_GEM_COLUMNS:
            if table_name not in existing_tables:
                continue

            columns = {
                c["name"] for c in inspector.get_columns(table_name)
            }

            if column_name in columns:
                conn.execute(
                    text(
                        f"ALTER TABLE {quote(table_name)} "
                        f"ALTER COLUMN {quote(column_name)} SET DEFAULT 0"
                    )
                )


async def init_db():
    from app import models  # noqa: F401

    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
        await connection.run_sync(_add_missing_columns)


async def close_db():
    await engine.dispose()