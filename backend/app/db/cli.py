"""Run from backend/: python -m app.db.cli --help. Never prints credentials."""
import argparse
import getpass
import sys

from sqlalchemy.exc import SQLAlchemyError

from app.core.config import Settings
from app.db.bootstrap import BootstrapError, bootstrap_admin
from app.db.database import DatabaseConfigurationError, connection_status, create_database_engine


def main(argv=None):
    parser = argparse.ArgumentParser(description="PBL6 explicit database tools (no automatic schema changes)")
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("check", help="Read-only SELECT 1; does not inspect or alter schema")
    check.add_argument("--direct", action="store_true", help="Check direct URL instead of pooled URL")
    admin = commands.add_parser("bootstrap-admin", help="Interactively create the FIRST Admin after migrations")
    admin.add_argument("--email", required=True)
    admin.add_argument("--name", required=True)
    args = parser.parse_args(argv)
    engine = None
    try:
        settings = Settings()
        direct = args.command == "bootstrap-admin" or args.direct
        secret = settings.database_url_direct if direct else settings.database_url
        if args.command == "bootstrap-admin":
            if not sys.stdin.isatty():
                raise BootstrapError("An interactive terminal is required; no password flags or environment input are accepted.")
            print("Target: configured DIRECT database. Confirm the Neon development branch in your private .env first.")
            if input("Type CREATE FIRST ADMIN to continue: ") != "CREATE FIRST ADMIN":
                print("Cancelled; no account was created.")
                return 1
            password = getpass.getpass("New Admin password (12–128 characters): ")
            if password != getpass.getpass("Confirm password: "):
                raise BootstrapError("Passwords do not match.")
            engine = create_database_engine(secret, direct=True)
            bootstrap_admin(engine, args.email, args.name, password)
            print("First Admin created and audited. No email was sent.")
        else:
            engine = create_database_engine(secret, direct=direct)
            if connection_status(engine) != "ok":
                raise DatabaseConfigurationError("Database check failed.")
            print(f"Database connectivity ({'direct' if direct else 'pooled'}): ok (read-only SELECT 1).")
        return 0
    except (BootstrapError, DatabaseConfigurationError) as error:
        print(str(error), file=sys.stderr)
        return 1
    except (SQLAlchemyError, ValueError):
        print("Database operation failed; details suppressed to protect credentials. Check configuration, connectivity and migration status.", file=sys.stderr)
        return 1
    except (KeyboardInterrupt, EOFError):
        print("Cancelled; unfinished work was rolled back.", file=sys.stderr)
        return 1
    finally:
        if engine is not None:
            engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
