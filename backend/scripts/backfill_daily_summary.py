"""Schedule and rebuild Daily Summary for an inclusive date range."""

import argparse
import sys
from datetime import date
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.engine import URL


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("start", type=date.fromisoformat)
    parser.add_argument("end", type=date.fromisoformat)
    parser.add_argument("--sqlite", type=Path, help="Use this existing SQLite database instead of the configured DB")
    parser.add_argument("--force", action="store_true", help="Invalidate all scheduled dates in the range first")
    parser.add_argument("--dry-run", action="store_true", help="Print the range without connecting")
    args = parser.parse_args()
    if not 0 <= (args.end - args.start).days < 366:
        parser.error("choose an inclusive range of 1 to 366 days")
    if args.dry_run:
        print(f"would schedule {args.start} through {args.end}")
        return 0

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
    from database import DailySummaryCoverage, DailySummaryFact, engine as configured_engine
    from features.daily_summary.projection import dates_between, rebuild_day, schedule_days

    engine = configured_engine
    if args.sqlite is not None:
        if not args.sqlite.is_file():
            parser.error("--sqlite must point to an existing database")
        engine = create_engine(URL.create("sqlite", database=str(args.sqlite.resolve())))
    try:
        DailySummaryCoverage.__table__.create(engine, checkfirst=True)
        DailySummaryFact.__table__.create(engine, checkfirst=True)
        days = list(dates_between(args.start, args.end))
        schedule_days(engine, days, force=args.force)
        incomplete = False
        for day in days:
            result = rebuild_day(engine, day)
            print(f"{day} {result}")
            incomplete |= result == "changed"
        return int(incomplete)
    finally:
        engine.dispose()


if __name__ == "__main__":
    sys.exit(main())
