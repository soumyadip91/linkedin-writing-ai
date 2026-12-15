"""Write the OpenAPI schema to a file so the frontend can generate its typed client.

Usage: uv run python -m app.scripts.export_openapi ../frontend/openapi.json
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from app.main import create_app


def main() -> None:
    target = Path(sys.argv[1] if len(sys.argv) > 1 else "openapi.json")
    schema = create_app().openapi()
    target.write_text(json.dumps(schema, indent=2, sort_keys=True) + "\n")
    print(f"Wrote {target} ({len(schema['paths'])} paths)")


if __name__ == "__main__":
    main()
