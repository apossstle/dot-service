import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ingest.overpass import OVERPASS_URL, fetch, to_feature_collection
QUERY = """
[out:json][timeout:170];
area["ISO3166-2"="RU-MOW"][admin_level=4]->.m;
rel(area.m)["boundary"="administrative"]["admin_level"="8"];
out geom;
"""
DEFAULT_OUT = Path(__file__).resolve().parent / "data" / "moscow_districts.geojson"


def main():
    p = argparse.ArgumentParser(description="Download Moscow district boundaries from OSM into GeoJSON")
    p.add_argument("--out", type=str, default=str(DEFAULT_OUT))
    p.add_argument("--url", type=str, default=OVERPASS_URL)
    p.add_argument("--input", type=str, default=None, help="raw Overpass JSON instead of downloading")
    args = p.parse_args()

    if args.input:
        with open(args.input, encoding="utf-8") as f:
            data = json.load(f)
    else:
        data = fetch(QUERY, url=args.url, timeout=200)
    collection = to_feature_collection(data, relations_only=True)

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        json.dump(collection, f, ensure_ascii=False)
    print(f"{len(collection['features'])} districts -> {out}")


if __name__ == "__main__":
    main()
