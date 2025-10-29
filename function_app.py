"""
Sample Azure Functions (Python) demonstrating:
 1. Using cProfile to locate CPU-bound bottlenecks.
 2. Accelerating independent heavy computations with ProcessPoolExecutor.

Endpoints:
  /api/serial_profile_trigger   -> Serial execution + cProfile (profiling scenario)
  /api/serial                   -> Serial execution (no profiling) for baseline timing
  /api/parallel                 -> Parallel execution using ProcessPoolExecutor
  /api/compare                  -> Serial vs Parallel speed comparison in one call

Scenario:
  A naive recursive Fibonacci is intentionally slow. cProfile shows that most
  time is spent inside the fib function. We then mitigate by distributing
  multiple Fibonacci computations across processes, bypassing the GIL.

Notes:
  - First parallel invocation can be slower due to process spawn overhead.
  - Keep input sizes moderate (e.g., 34-36) to avoid long cold-start times.
  - This sample favors clarity over micro-optimizations (no memoization).
"""

import azure.functions as func
import json
import logging
import cProfile
import pstats
import io
import sys
import time
from datetime import datetime
from concurrent.futures import ProcessPoolExecutor
from typing import List

# -------- Logging setup --------
logger = logging.getLogger("cpubound")
logger.setLevel(logging.INFO)
if not logger.handlers:
    handler = logging.StreamHandler(stream=sys.stdout)
    handler.setFormatter(logging.Formatter(
        fmt="%(asctime)s %(levelname)-8s %(name)s %(message)s",
        datefmt="%H:%M:%S"))
    logger.addHandler(handler)

app = func.FunctionApp()

# -------- CPU-heavy task (naive recursive Fibonacci) --------
def fib(n: int) -> int:
    """Naive recursive Fibonacci (intentionally inefficient for demonstration)."""
    if n < 2:
        return n
    return fib(n - 1) + fib(n - 2)

DEFAULT_NUMS = [34, 35, 36, 35]

def parse_nums_param(raw: str | None) -> List[int]:
    """Parse comma-separated integers from query string; fallback to DEFAULT_NUMS."""
    if not raw:
        return DEFAULT_NUMS
    try:
        return [int(x) for x in raw.split(',') if x.strip()]
    except ValueError:
        return DEFAULT_NUMS

def run_serial(nums: List[int]):
    """Run Fibonacci computations serially; return (results, duration_seconds)."""
    start = time.perf_counter()
    results = [(n, fib(n)) for n in nums]
    duration = time.perf_counter() - start
    return results, duration

def run_parallel(nums: List[int]):
    """Run Fibonacci computations in parallel using process pool; return (results, duration)."""
    start = time.perf_counter()
    with ProcessPoolExecutor() as executor:
        values = list(executor.map(fib, nums))
    duration = time.perf_counter() - start
    return list(zip(nums, values)), duration

def build_compare_payload(nums, serial_results, serial_dur, parallel_results, parallel_dur):
    speedup = serial_dur / parallel_dur if parallel_dur > 0 else None
    return {
        "input_nums": nums,
        "serial": {
            "duration_sec": round(serial_dur, 4),
            "results": [{"n": n, "fib": v} for n, v in serial_results]
        },
        "parallel": {
            "duration_sec": round(parallel_dur, 4),
            "results": [{"n": n, "fib": v} for n, v in parallel_results]
        },
        "speedup": round(speedup, 2) if speedup else None,
        "note": "First parallel call may include process spawn overhead."
    }

# -------- Endpoints --------
@app.route(route="serial_profile_trigger", auth_level=func.AuthLevel.ANONYMOUS)
def serial_profile_trigger(req: func.HttpRequest) -> func.HttpResponse:
    """Serial execution of multiple Fibonacci tasks with cProfile.

    Query: nums=34,35,36  (optional)
    Returns profiling top lines and duration.
    """
    nums = parse_nums_param(req.params.get("nums"))
    profiler = cProfile.Profile()
    profiler.enable()
    start_dt = datetime.utcnow()
    results = []
    for n in nums:
        results.append({"n": n, "fib": fib(n)})
    end_dt = datetime.utcnow()
    profiler.disable()

    s = io.StringIO()
    pstats.Stats(profiler, stream=s).sort_stats("cumtime").print_stats(15)
    stats_text = s.getvalue()
    logger.info("Serial profile completed nums=%s duration=%.3fs", nums, (end_dt - start_dt).total_seconds())

    payload = {
        "mode": "serial_profile",
        "nums": nums,
        "results": results,
        "started_utc": start_dt.isoformat() + "Z",
        "ended_utc": end_dt.isoformat() + "Z",
        "duration_seconds": round((end_dt - start_dt).total_seconds(), 4),
        "profiling_top": stats_text.splitlines()[:25]
    }
    return func.HttpResponse(
        body=json.dumps(payload, ensure_ascii=False, indent=2),
        status_code=200,
        mimetype="application/json"
    )

@app.route(route="serial", auth_level=func.AuthLevel.ANONYMOUS)
def serial(req: func.HttpRequest) -> func.HttpResponse:
    """Serial execution without profiling for baseline timing."""
    nums = parse_nums_param(req.params.get("nums"))
    logger.info("Serial start nums=%s", nums)
    results, dur = run_serial(nums)
    payload = {
        "mode": "serial",
        "nums": nums,
        "duration_sec": round(dur, 4),
        "results": [{"n": n, "fib": v} for n, v in results]
    }
    logger.info("Serial done duration=%.3fs", dur)
    return func.HttpResponse(json.dumps(payload, ensure_ascii=False, indent=2), mimetype="application/json")

@app.route(route="parallel", auth_level=func.AuthLevel.ANONYMOUS)
def parallel(req: func.HttpRequest) -> func.HttpResponse:
    """Parallel execution using ProcessPoolExecutor."""
    nums = parse_nums_param(req.params.get("nums"))
    logger.info("Parallel start nums=%s", nums)
    results, dur = run_parallel(nums)
    payload = {
        "mode": "parallel",
        "nums": nums,
        "duration_sec": round(dur, 4),
        "results": [{"n": n, "fib": v} for n, v in results],
        "note": "Includes process spawn cost if first call."
    }
    logger.info("Parallel done duration=%.3fs", dur)
    return func.HttpResponse(json.dumps(payload, ensure_ascii=False, indent=2), mimetype="application/json")

@app.route(route="compare", auth_level=func.AuthLevel.ANONYMOUS)
def compare(req: func.HttpRequest) -> func.HttpResponse:
    """Compare serial vs parallel execution and show speedup."""
    nums = parse_nums_param(req.params.get("nums"))
    logger.info("Compare start nums=%s", nums)
    serial_results, serial_dur = run_serial(nums)
    parallel_results, parallel_dur = run_parallel(nums)
    payload = build_compare_payload(nums, serial_results, serial_dur, parallel_results, parallel_dur)
    logger.info("Compare done serial=%.3fs parallel=%.3fs speedup=%s", serial_dur, parallel_dur, payload["speedup"])
    return func.HttpResponse(json.dumps(payload, ensure_ascii=False, indent=2), mimetype="application/json")

