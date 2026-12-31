#!/bin/sh
set -e

echo "Verifying database readiness..."
python -c "
import time, os, sys
from urllib.parse import urlparse

db_url = os.getenv('DATABASE_URL', '')
if 'postgresql' in db_url or 'postgres' in db_url:
    try:
        import psycopg2
        p = urlparse(db_url)
        user = p.username
        password = p.password
        host = p.hostname or 'localhost'
        port = p.port or 5432
        dbname = p.path.lstrip('/') or 'edufeedia'
        if not user or not password:
            print('Database URL must include explicit username and password.')
            sys.exit(1)

        for attempt in range(1, 31):
            try:
                conn = psycopg2.connect(host=host, port=port, user=user, password=password, dbname=dbname, connect_timeout=3)
                conn.close()
                print('Database connected successfully.')
                sys.exit(0)
            except Exception as e:
                print(f'Waiting for database (attempt {attempt}/30)...')
                time.sleep(2)
        print('Failed to connect to database after 30 attempts.')
        sys.exit(1)
    except ImportError:
        pass
"

echo "Running Alembic baseline migrations..."
if [ "${ALLOW_MIGRATION_FAILURE:-false}" = "true" ]; then
    python -m alembic upgrade head || echo "WARNING: Migration failed but ALLOW_MIGRATION_FAILURE=true"
else
    python -m alembic upgrade head
fi

echo "Starting Edufeedia API..."
exec "$@"
