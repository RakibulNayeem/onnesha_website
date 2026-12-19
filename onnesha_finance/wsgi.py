import logging
import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "onnesha_finance.settings")

application = get_wsgi_application()


def migrate_on_start():
    """Apply pending migrations when a new server instance starts on Vercel.

    Vercel's Python build does not run build_files.sh, so deploys used to leave the database behind the code.
    The check is one cheap query; when migrations are pending, a Postgres advisory lock makes sure only one
    instance applies them while the others wait and then find nothing to do. A failure is logged, never raised,
    so a database hiccup cannot stop the site from starting."""
    if not (os.environ.get("VERCEL") and os.environ.get("DATABASE_URL")):
        return
    try:
        from django.core.management import call_command
        from django.db import connection
        from django.db.migrations.executor import MigrationExecutor

        if not MigrationExecutor(connection).migration_plan(MigrationExecutor(connection).loader.graph.leaf_nodes()):
            return
        with connection.cursor() as cur:
            cur.execute("SELECT pg_advisory_lock(7240001)")
            try:
                call_command("migrate", interactive=False, verbosity=1)
            finally:
                cur.execute("SELECT pg_advisory_unlock(7240001)")
    except Exception:
        logging.getLogger(__name__).exception("Automatic migration on start failed")


migrate_on_start()

# Vercel's Python runtime looks for a callable named `app`.
app = application
