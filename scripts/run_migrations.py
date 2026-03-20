#!/usr/bin/env python3
"""Run SQL migration files against the configured DATABASE_URL."""
import os
import sys
import psycopg2
from dotenv import load_dotenv

load_dotenv()


def run_migration(sql_file: str):
    db_url = os.getenv('DATABASE_URL')
    if not db_url:
        print("ERROR: DATABASE_URL not set")
        sys.exit(1)

    with open(sql_file, 'r') as f:
        sql = f.read()

    conn = psycopg2.connect(db_url, sslmode='require')
    try:
        with conn.cursor() as cur:
            cur.execute(sql)
        conn.commit()
        print(f"Migration applied: {sql_file}")
    except Exception as e:
        conn.rollback()
        print(f"ERROR applying {sql_file}: {e}")
        raise
    finally:
        conn.close()


if __name__ == '__main__':
    files = sys.argv[1:] or ['scripts/migrations/add_indexes.sql']
    for f in files:
        run_migration(f)
