"""Rehearse pg_dump/pg_restore of a seeded disposable local database.
Does not read or modify remote backups. Does not log row values.
"""
import hashlib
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
        # Compare the contents of all tables, not only row counts in a handful
        # of often-empty tables. Never print row values or digest values.
        rows = {}
        with engine.connect().execution_options(isolation_level="REPEATABLE READ") as c, c.begin():
            c.execute(text("SET LOCAL TIME ZONE 'UTC'"))
            c.execute(text("SET LOCAL DateStyle TO 'ISO, YMD'"))
            for table in columns:
                quoted = engine.dialect.identifier_preparer.quote(table)
                digest = hashlib.sha256()
                count = 0
                result = c.execution_options(stream_results=True).execute(
                    text(f"SELECT row_to_json(t)::text AS row_text FROM {quoted} t ORDER BY row_to_json(t)::text COLLATE \"C\""))
                for row in result:
                    digest.update(row[0].encode("utf-8") + b"\n")
                    count += 1
                rows[table] = (count, digest.hexdigest())
        return columns, rows
    with source.connect() as c:
        server_major = int(c.scalar(text("SHOW server_version_num"))) // 10000
    for tool in ("pg_dump", "pg_restore"):
        version = subprocess.check_output([tool, "--version"], text=True).split()[-1]
        if int(version.split(".")[0]) != server_major:
            raise SystemExit(f"{tool} and source PostgreSQL must have the same major version")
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
        counts = {table: value[0] for table, value in before[1].items()}
        print(json.dumps({"postgres_major": server_major, "schema_tables": len(before[0]),
                          "tables_with_data": sum(n > 0 for n in counts.values()), "total_rows": sum(counts.values()),
                          "rows_by_selected_table": {table: counts[table] for table in TABLES},
                          "dump_bytes": size, "schema_and_row_counts_match": before[0] == after[0] and
                          {t: x[0] for t, x in before[1].items()} == {t: x[0] for t, x in after[1].items()},
                          "all_table_contents_match": ok}, ensure_ascii=False))
        return 0 if ok else 1
    finally:
        source.dispose(); dest.dispose()
        with admin.connect() as c:
            c.execute(text(f'DROP DATABASE "{name}" WITH (FORCE)'))
        admin.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
