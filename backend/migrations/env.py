from alembic import context

from stockwise.config import Settings
from stockwise.db import Base, database_engine

settings = Settings.from_environment()
if context.is_offline_mode():
    context.configure(url=settings.database_url, target_metadata=Base.metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
else:
    settings.storage.mkdir(parents=True, exist_ok=True)
    engine = database_engine(settings.database_url)
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=Base.metadata)
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()

