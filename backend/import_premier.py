r"""
CLI runner to import Premier Group's public product catalog, fillable PDF applications,
policy wordings, and underwriter contacts into TwinCover's Carrier Knowledge Base.

Usage (from backend/ directory):
    ..\.venv\Scripts\python.exe import_premier.py
    ..\.venv\Scripts\python.exe import_premier.py --limit-products 5 --no-unlinked-apps
"""

import argparse
import asyncio
import json
import os
import sys

# Ensure backend/ is on sys.path and cwd so relative sqlite:///./twincover.db resolves to backend/twincover.db
BACKEND_DIR = os.path.dirname(os.path.abspath(__file__))
os.chdir(BACKEND_DIR)
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from app.core.database import SessionLocal
from app.core.init_db import init_db
from app.services.premier_importer import premier_importer


async def main():
    parser = argparse.ArgumentParser(description="Import Premier Group catalog into TwinCover.")
    parser.add_argument("--limit-products", type=int, default=None, help="Limit number of product pages (for quick test runs).")
    parser.add_argument("--no-unlinked-apps", action="store_true", help="Skip sweeping applications-sitemap.xml for unlinked applications.")
    parser.add_argument("--skip-wordings", action="store_true", help="Skip downloading policy wordings/endorsements.")
    parser.add_argument("--skip-rag", action="store_true", help="Skip indexing into ChromaDB carrier_knowledge collection.")
    parser.add_argument("--ollama-embeddings", action="store_true", help="Use Ollama nomic-embed-text embeddings instead of ChromaDB default embeddings.")
    args = parser.parse_args()

    print("Initializing TwinCover database schema...")
    init_db()

    db = SessionLocal()
    try:
        stats = await premier_importer.sync(
            db=db,
            limit_products=args.limit_products,
            include_unlinked_apps=not args.no_unlinked_apps,
            import_wordings=not args.skip_wordings,
            index_rag=not args.skip_rag,
            use_ollama_embeddings=args.ollama_embeddings,
            progress_cb=lambda msg: print(f"[Premier Importer] {msg}", flush=True),
        )
        print("\n=== Premier Import Summary ===")
        print(json.dumps({k: v for k, v in stats.items() if k != "errors"}, indent=2))
        if stats.get("errors"):
            print(f"Errors ({len(stats['errors'])}):")
            for err in stats["errors"][:10]:
                print("  -", err)
    finally:
        db.close()


if __name__ == "__main__":
    asyncio.run(main())
