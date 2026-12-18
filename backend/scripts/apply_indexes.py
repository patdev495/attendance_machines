"""Inventory or apply the additive indexes used by attendance queries."""

import argparse
import sys
from pathlib import Path

from sqlalchemy import create_engine, inspect
from sqlalchemy.engine import URL
from sqlalchemy.exc import SQLAlchemyError


INDEXES = (
    ("AttendanceLogs", "idx_logs_time_id", ("attendance_time", "id")),
    ("AttendanceLogs", "idx_logs_date", ("attendance_date",)),
    ("AttendanceLogs", "idx_logs_employee_time", ("employee_id", "attendance_time")),
    ("AttendanceLogs", "idx_attendance_logs_machine_date_employee_time",
     ("machine_ip", "attendance_date", "employee_id", "attendance_time")),
    ("EmployeeDailyShifts", "idx_daily_shifts_date_employee", ("work_date", "employee_id")),
)


def index_commands_for_dialect(dialect_name: str) -> list[str]:
    """Report the DDL candidates. Application checks existing definitions first."""
    if dialect_name not in {"sqlite", "mssql"}:
        raise ValueError(f"Unsupported database dialect: {dialect_name}")
    return [
        f"CREATE INDEX {name} ON {table} ({', '.join(columns)})"
        for table, name, columns in INDEXES
    ]


def inventory(connection, table, schema):
    if connection.dialect.name == "mssql":
        return connection.exec_driver_sql("""
            SELECT i.name, c.name, ic.is_descending_key, i.is_disabled, i.has_filter
            FROM sys.tables t JOIN sys.schemas s ON s.schema_id = t.schema_id
            JOIN sys.indexes i ON i.object_id = t.object_id
            JOIN sys.index_columns ic ON ic.object_id = i.object_id AND ic.index_id = i.index_id
            JOIN sys.columns c ON c.object_id = t.object_id AND c.column_id = ic.column_id
            WHERE s.name = ? AND t.name = ? AND ic.key_ordinal > 0
            ORDER BY i.name, ic.key_ordinal
        """, (schema, table)).all()

    def identifier(name):
        return connection.dialect.identifier_preparer.quote_identifier(name)

    return [
        (name, column, descending, False, partial)
        for _, name, _, _, partial in connection.exec_driver_sql(
            f"PRAGMA index_list({identifier(table)})"
        )
        for _, _, column, descending, collation, is_key in connection.exec_driver_sql(
            f"PRAGMA index_xinfo({identifier(name)})"
        )
        if is_key
    ]


def run(engine, apply: bool, *, only=(), online=False) -> int:
    if engine.dialect.name not in {"sqlite", "mssql"}:
        raise ValueError(f"Unsupported database dialect: {engine.dialect.name}")

    failed = False
    quote = engine.dialect.identifier_preparer.quote_identifier
    for table, required_name, keys in INDEXES:
        if only and required_name not in only:
            continue
        label = f"{table}({', '.join(keys)})"
        created = False
        try:
            with engine.begin() as connection:
                inspector = inspect(connection)
                schema = inspector.default_schema_name
                if not inspector.has_table(table, schema=schema):
                    print(f"missing table {schema}.{table}")
                    failed = True
                    continue

                definitions = {}
                for name, column, descending, disabled, filtered in inventory(connection, table, schema):
                    definitions.setdefault(name, []).append((column, descending, disabled, filtered))
                equivalents = [
                    name for name, columns in definitions.items()
                    if tuple(column[0] for column in columns[:len(keys)]) == keys
                    and len({column[1] for column in columns[:len(keys)]}) == 1
                    and not any(column[2] or column[3] for column in columns)
                ]
                if equivalents:
                    print(f"ready {label} [{', '.join(equivalents)}]")
                elif required_name.casefold() in {name.casefold() for name in definitions}:
                    print(f"conflict {label} [{required_name}]")
                    failed = True
                elif apply:
                    index = quote(required_name)
                    target = quote(table)
                    if connection.dialect.name == "sqlite":
                        index = f"{quote(schema)}.{index}"
                    else:
                        target = f"{quote(schema)}.{target}"
                    columns = ", ".join(quote(key) for key in keys)
                    options = " WITH (ONLINE = ON)" if online else ""
                    if connection.dialect.name == "mssql":
                        connection.exec_driver_sql("SET LOCK_TIMEOUT 5000")
                    connection.exec_driver_sql(f"CREATE INDEX {index} ON {target} ({columns}){options}")
                    created = True
                else:
                    print(f"missing {label}")
                    failed = True
            if created:
                print(f"created {label} [{required_name}]")
        except SQLAlchemyError as exc:
            print(f"error {label}: {exc}", file=sys.stderr)
            failed = True
    return int(failed)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("check", "apply"))
    parser.add_argument("--sqlite", type=Path, help="Use this existing SQLite database instead of the configured DB")
    parser.add_argument("--only", action="append", choices=[name for _, name, _ in INDEXES],
                        help="Limit the command to this candidate. May be repeated.")
    parser.add_argument("--online", action="store_true", help="Request an online MSSQL index build")
    args = parser.parse_args()
    if args.sqlite is not None:
        if not args.sqlite.is_file():
            parser.error("--sqlite must point to an existing database")
        engine = create_engine(URL.create("sqlite", database=str(args.sqlite.resolve())))
    else:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
        from database import engine

    try:
        if args.online and (args.command != "apply" or engine.dialect.name != "mssql"):
            parser.error("--online requires an MSSQL apply")
        return run(engine, apply=args.command == "apply", only=args.only, online=args.online)
    finally:
        engine.dispose()


if __name__ == "__main__":
    sys.exit(main())
