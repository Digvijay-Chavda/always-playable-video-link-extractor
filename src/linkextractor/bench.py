"""Measurable reliability: run the pipeline over a corpus of URLs and report metrics."""
from __future__ import annotations

import json
import statistics
from collections import Counter, defaultdict

from .pipeline import Pipeline


def run_bench(urls: list, pipeline: Pipeline) -> dict:
    rows, per_ex = [], defaultdict(lambda: Counter())
    lat = []
    status = Counter()
    bins = defaultdict(lambda: [0, 0])     # confidence bucket -> [validated_ok, total]
    for u in urls:
        r = pipeline.run(u)
        status[r.status.value] += 1
        lat.append(r.elapsed_ms)
        for rep in r.reports:
            per_ex[rep.name][rep.status] += 1
            per_ex[rep.name]["ms"] += rep.ms
        for f in r.formats:
            if f.validation is None:
                continue
            b = min(int(f.confidence * 10) / 10, 0.9)
            bins[b][1] += 1
            bins[b][0] += int(f.validation.ok)
        rows.append({"url": u, "status": r.status.value, "formats": len(r.formats),
                     "qualities": r.available_qualities(), "confidence": round(r.confidence, 3),
                     "elapsed_ms": r.elapsed_ms})
    n = max(len(urls), 1)
    ex = {}
    for name, c in per_ex.items():
        runs = c["ok"] + c["no_media"] + c["error"]
        ex[name] = {"ok": c["ok"], "no_media": c["no_media"], "error": c["error"], "skipped": c["skipped"],
                    "hit_rate": round(c["ok"] / runs, 3) if runs else None,
                    "avg_ms": round(c["ms"] / max(runs + c["skipped"], 1))}
    return {
        "urls": len(urls),
        "status_counts": dict(status),
        "success_rate": round(status["success"] / n, 3),
        "usable_rate": round((status["success"] + status["partial"]) / n, 3),
        "latency_ms": {"median": int(statistics.median(lat)) if lat else 0,
                       "p95": int(sorted(lat)[int(0.95 * (len(lat) - 1))]) if lat else 0},
        "per_extractor": ex,
        "confidence_calibration": {f"{k:.1f}-{k + 0.1:.1f}": {"validated_ok": v[0], "total": v[1],
                                                               "observed_rate": round(v[0] / v[1], 3)}
                                   for k, v in sorted(bins.items())},
        "rows": rows,
    }


def dump(report: dict) -> str:
    return json.dumps(report, indent=2)
