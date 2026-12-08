"""Create the database named in TEST_DATABASE_URL if it does not exist yet."""

from __future__ import annotations

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from tenderwatch.settings import get_settings


def main() -> int:
    settings = get_settings()
    if not settings.test_database_url:
        print("TEST_DATABASE_URL is not set")
        return 1
    target = make_url(settings.test_database_url)
    admin = create_engine(target.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        exists = conn.execute(
            text("select 1 from pg_database where datname = :n"), {"n": target.database}
        ).first()
        if exists:
            print(f"{target.database} already exists")
        else:
            conn.execute(text(f'create database "{target.database}"'))
            print(f"created {target.database}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
