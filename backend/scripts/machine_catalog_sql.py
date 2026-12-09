"""D-313: печатает migrations/097_machine_catalog.sql из assets/machine_catalog.json."""
import sys

from app.services.machine_catalog import sql

if __name__ == "__main__":
    sys.stdout.write(sql())
