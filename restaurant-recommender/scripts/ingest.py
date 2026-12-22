"""Build data/processed/restaurants.parquet and metadata.json from the Zomato dataset.

Usage:
    python scripts/ingest.py                      # download from Hugging Face
    python scripts/ingest.py --input zomato.csv   # use a local copy of the CSV
"""

import argparse
import logging
import sys
from pathlib import Path

from app.config import get_settings
from app.data.ingestion import IngestionError, run


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--input", type=Path, help="Local zomato.csv instead of downloading")
    parser.add_argument("--data-path", type=Path, help="Override DATA_PATH")
    parser.add_argument("--metadata-path", type=Path, help="Override METADATA_PATH")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    settings = get_settings()
    try:
        summary = run(settings, args.input, args.data_path, args.metadata_path)
    except IngestionError as exc:
        logging.error("Ingestion failed: %s", exc)
        return 1

    print(
        f"Raw rows:          {summary.raw_rows}\n"
        f"Dropped (invalid): {summary.dropped_rows}\n"
        f"Duplicates merged: {summary.duplicates_merged}\n"
        f"Final restaurants: {summary.final_rows}\n"
        f"Locations:         {summary.locations}\n"
        f"Cuisines:          {summary.cuisines}\n"
        f"Dataset version:   {summary.dataset_version}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
