"""Bake the app into a static site.

Speros recomputes once a morning and is read-only for the rest of the day,
so it does not need a server at all — every endpoint's response can be a
file on a CDN. That makes it deployable to GitHub Pages, Vercel, Netlify or
any bucket, for free, with no database to keep alive.

What changes in static mode:
  * every GET endpoint becomes a JSON file under data/
  * /api/predict (tap-anywhere) runs in the browser instead, against the
    same baked grids and the species rules exported alongside them
  * adding a community report is stored locally on the device only — there
    is no server to accept it

Usage:  python -m scripts.build_static [--out dist] [--demo]
"""
import argparse
import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import api, config, db, geo  # noqa: E402
from app.scoring import species as species_rules  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
FRONTEND = ROOT / "frontend"


def write(path: Path, payload) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, separators=(",", ":"))
    path.write_text(text)
    return len(text)


def export_species_rules() -> dict:
    """The rule tables, so the browser scores species with the same numbers.

    Only the data is exported; the browser reimplements the (small) scoring
    function. tests/test_static.py checks the two agree.
    """
    return {
        key: {
            "label": r["label"],
            "season": {str(m): v for m, v in r["season"].items()},
            "temp_f": r["temp_f"],
            "temp_ideal_f": r["temp_ideal_f"],
            "structures": r["structures"],
            "pelagic": r["pelagic"],
        }
        for key, r in species_rules.SPECIES_RULES.items()
    }


def build(out_dir: Path) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    data = out_dir / "data"
    if data.exists():
        shutil.rmtree(data)
    data.mkdir(parents=True)

    stats, total = {}, 0

    def emit(name, payload):
        nonlocal total
        n = write(data / name, payload)
        total += n
        stats[name] = n

    spots = api.list_spots()
    emit("spots.json", spots)
    for s in spots["spots"]:
        emit(f"spot-{s['id']}.json", api.spot_detail(s["id"]))

    emit("paddy-heatmap.json", api.paddy_heatmap())
    emit("sst-heatmap.json", api.sst_heatmap())
    emit("paddies.json", api.paddies())
    emit("current-grid.json", api.current_grid())
    emit("coastline.json", api.coastline())
    emit("context.json", api.daily_context())
    emit("reports.json", api.list_reports(limit=50))
    emit("species-rules.json", export_species_rules())
    emit("build.json", {
        "built_at": datetime.now(timezone.utc).isoformat(),
        "date": spots["date"],
        "spot_count": len(spots["spots"]),
        "static": True,
    })

    # --- static shell -----------------------------------------------------
    shutil.copytree(FRONTEND / "vendor", out_dir / "vendor", dirs_exist_ok=True)
    html = (FRONTEND / "index.html").read_text()
    html = html.replace(
        "<script src=\"/static/vendor/leaflet.js\"></script>",
        "<script>window.SPEROS_STATIC = true;</script>\n"
        "<script src=\"vendor/leaflet.js\"></script>")
    html = html.replace('href="/static/vendor/leaflet.css"',
                        'href="vendor/leaflet.css"')
    (out_dir / "index.html").write_text(html)

    for extra in ("manifest.webmanifest", "sw.js", "offline.html",
              "icon-192.png", "icon-512.png"):
        src = FRONTEND / extra
        if src.exists():
            shutil.copy(src, out_dir / extra)

    # SPAs on Pages/Netlify 404 on refresh without this; also a friendly
    # landing for a mistyped path.
    (out_dir / "404.html").write_text(
        '<meta http-equiv="refresh" content="0; url=./">')
    # Pages otherwise runs the tree through Jekyll and drops _-prefixed paths
    (out_dir / ".nojekyll").write_text("")

    return {"files": len(stats), "bytes": total, "out": str(out_dir)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="dist")
    ap.add_argument("--demo", action="store_true",
                    help="run the pipeline in demo mode first")
    ap.add_argument("--refresh", action="store_true",
                    help="run the live pipeline first")
    args = ap.parse_args()

    if args.demo or args.refresh:
        from app import pipeline
        config.DEMO_MODE = args.demo
        pipeline.run()

    conn = db.connect()
    n = conn.execute("SELECT COUNT(*) c FROM daily_conditions").fetchone()["c"]
    conn.close()
    if not n:
        print("No scores in the database — run `python -m app.pipeline` "
              "(or pass --refresh / --demo) first.", file=sys.stderr)
        return 1

    res = build(ROOT / args.out)
    print(f"built {res['files']} json files, "
          f"{res['bytes']/1024:.0f} KB of data -> {res['out']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
