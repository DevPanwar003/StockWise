from alembic import context

from stockwise import alert_models, decision_models, invoice_models, ledger_models, monitoring_models, purchase_models, receipt_models, report_models, outcome_models, session_models, supplier_models, subscription_models, tenant_models, worksheet_imports  # noqa: F401
from stockwise.config import Settings
from stockwise.db import Base, database_engine


def migrate(connection):
    context.configure(connection=connection, target_metadata=Base.metadata)
    with context.begin_transaction():
        context.run_migrations()


provided = context.config.attributes.get("connection")
if provided is not None:
    migrate(provided)
else:
    settings = Settings.from_environment()
    if context.is_offline_mode():
        context.configure(url=settings.database_url, target_metadata=Base.metadata, literal_binds=True)
        with context.begin_transaction():
            context.run_migrations()
    else:
        settings.storage.mkdir(parents=True, exist_ok=True)
        engine = database_engine(settings.database_url)
        try:
            with engine.connect() as connection:
                migrate(connection)
        finally:
            engine.dispose()
