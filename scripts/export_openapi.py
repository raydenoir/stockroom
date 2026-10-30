import argparse
import json
from pathlib import Path

from app.main import app


def main():
    parser = argparse.ArgumentParser(description="Сохранение и проверка OpenAPI")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    path = Path(__file__).resolve().parents[1] / "docs" / "openapi.json"
    schema = app.openapi()
    if args.check:
        if json.loads(path.read_text(encoding="utf-8")) != schema:
            raise SystemExit("OpenAPI changed, run python -m scripts.export_openapi")
        print("OpenAPI matches the application")
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(schema, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )


if __name__ == "__main__":
    main()
