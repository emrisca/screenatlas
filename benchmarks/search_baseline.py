"""Synthetic CLI search baseline. Run: py -3.12 -B -m benchmarks.search_baseline"""
from contextlib import closing
import hashlib
import json
import platform
from pathlib import Path
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import time

from screenatlas.library import init_catalog


REPO = Path(__file__).resolve().parents[1]
SIZES = (100, 1000, 3000)
TRIALS = 5


def build_catalog(root, size):
    root.mkdir()
    init_catalog(root)
    with closing(sqlite3.connect(root / "catalog.sqlite3")) as db, db:
        db.execute("INSERT INTO apps VALUES (1, 'Example App')")
        db.execute("INSERT INTO flows VALUES (1, 'Checkout', 1)")
        db.execute("INSERT INTO tags VALUES (1, 'purchase')")
        db.executemany("INSERT INTO screenshots VALUES (?, ?, ?)",
                       ((i, f"screens/{i:08}.png", hashlib.sha256(str(i).encode()).hexdigest())
                        for i in range(1, size + 1)))
        db.executemany("""INSERT INTO screenshot_metadata
            (screenshot_id, app_id, flow_id, platform, screen, notes, width, height, file_type)
            VALUES (?, 1, 1, ?, 'receipt', ?, ?, 800, 'PNG')""",
            ((i, "mobile" if i % 3 == 0 else "web", "checkout needle" if i % 10 == 0 else "checkout ordinary",
              1200 if i % 2 == 0 else 640) for i in range(1, size + 1)))
        db.executemany("INSERT INTO screenshot_tags VALUES (?, 1)", ((i,) for i in range(1, size + 1) if i % 5 == 0))
        db.executemany("INSERT INTO provenance (screenshot_id, source_url, notes) VALUES (?, ?, ?)",
                       ((i, f"https://example.invalid/screen/{i}", "synthetic reference")
                        for i in range(1, size + 1)))


def main():
    print(json.dumps({"python": sys.version, "sqlite": sqlite3.sqlite_version,
                      "platform": platform.platform(), "processor": platform.processor(),
                      "trials": TRIALS, "sizes": SIZES}))
    with tempfile.TemporaryDirectory(prefix=".screenatlas-benchmark-", dir=REPO) as temp:
        for size in SIZES:
            root = Path(temp) / str(size)
            build_catalog(root, size)
            expected_text = [i for i in range(1, size + 1) if i % 10 == 0]
            expected_filtered = [i for i in range(1, size + 1) if i % 30 == 0]
            workloads = {
                "literal": (["needle"], expected_text),
                "fts": (["needle", "--fts"], expected_text),
                "filtered": (["needle", "--platform", "mobile", "--tag", "purchase", "--min-width", "1000"], expected_filtered),
            }
            for name, (arguments, expected) in workloads.items():
                samples = []
                for _ in range(TRIALS):
                    start = time.perf_counter()
                    result = subprocess.run([sys.executable, "-B", "-m", "screenatlas", "search", str(root), *arguments],
                                            cwd=REPO, capture_output=True, text=True, check=True)
                    samples.append((time.perf_counter() - start) * 1000)
                    actual = [item["id"] for item in json.loads(result.stdout)]
                    if actual != expected:
                        raise AssertionError(f"{name} at {size}: unexpected result IDs")
                print(json.dumps({"size": size, "mode": name, "matches": len(expected),
                                  "samples_ms": [round(value, 1) for value in samples],
                                  "median_ms": round(statistics.median(samples), 1),
                                  "min_ms": round(min(samples), 1), "max_ms": round(max(samples), 1)}), flush=True)


if __name__ == "__main__":
    main()
