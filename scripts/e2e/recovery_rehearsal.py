"""Rehearse pg_dump/pg_restore of a seeded disposable local database.
Does not read or modify remote backups. Does not log row values.
"""
import json
import os
import subprocess
import tempfile
import uuid
from pathlib import Path
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url

TABLES = ("deals", "tasks", "client_machines", "work_orders", "fleet_import_receipts", "office_ack_proofs")


def main():
    url = make_url(os.environ["DATABASE_URL"])
    if (os.getenv("BH_DISPOSABLE_DB") != "1" or os.getenv("APP_ENV") != "dev" or
            os.getenv("AUTH_PROVIDER") != "dev" or url.host not in ("127.0.0.1", "localhost", "::1")):
        raise SystemExit("Только локальная одноразовая dev-БД")
    source = create_engine(url)
    name = "bh_restore_" + uuid.uuid4().hex[:12]
    dst_url = url.set(database=name)
    admin = create_engine(url, isolation_level="AUTOCOMMIT")
    env = {**os.environ, "PGPASSWORD": url.password or ""}
    conn = ["-h", url.host, "-p", str(url.port or 5432), "-U", url.username]
    def run(*cmd):
        subprocess.run(cmd, env=env, check=True, timeout=300, stdout=subprocess.DEVNULL)
    def snapshot(engine):
        columns = {t: [(c["name"], str(c["type"]), c["nullable"]) for c in inspect(engine).get_columns(t)]
                   for t in sorted(inspect(engine).get_table_names())}
        with engine.connect() as c:
            counts = {t: c.scalar(text(f'SELECT count(*) FROM "{t}"')) for t in TABLES}
        return columns, counts
    with admin.connect() as c:
        c.execute(text(f'CREATE DATABASE "{name}"'))
    dest = create_engine(dst_url)
    try:
        before = snapshot(source)
        with tempfile.TemporaryDirectory(prefix="bh-recovery-") as path:
            dump = Path(path) / "database.dump"
            run("pg_dump", *conn, "-d", url.database, "-Fc", "-f", str(dump))
            size = dump.stat().st_size
            run("pg_restore", *conn, "-d", name, "--exit-on-error", "--no-owner", str(dump))
            after = snapshot(dest)
        ok = before == after
        print(json.dumps({"schema_tables": len(before[0]), "rows_by_selected_table": before[1],
                          "dump_bytes": size, "schema_and_row_counts_match": ok}, ensure_ascii=False))
        return 0 if ok else 1
    finally:
        source.dispose(); dest.dispose()
        with admin.connect() as c:
            c.execute(text(f'DROP DATABASE "{name}" WITH (FORCE)'))
        admin.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
