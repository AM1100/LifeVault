from alembic import context

from app.core.config import Config
from app.database.engine import Database
from app.models.tables import metadata

# The migration owns the virtual table and SQLite owns its shadow tables.
FTS_TABLES = {
    "assets_fts",
    "assets_fts_config",
    "assets_fts_content",
    "assets_fts_data",
    "assets_fts_docsize",
    "assets_fts_idx",
}


def include_name(name, type_, _parent_names):
    return type_ != "table" or name not in FTS_TABLES


def migrate(connection):
    context.configure(
        connection=connection,
        target_metadata=metadata,
        transactional_ddl=True,
        include_name=include_name,
    )
    with context.begin_transaction():
        context.run_migrations()


if context.is_offline_mode():
    context.configure(dialect_name="sqlite", target_metadata=metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
elif (connection := context.config.attributes.get("connection")) is not None:
    migrate(connection)
else:
    database = Database(Config.from_env().db_path)
    try:
        with database.write() as connection:
            migrate(connection)
    finally:
        database.engine.dispose()
