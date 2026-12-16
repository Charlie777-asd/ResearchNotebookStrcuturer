"""Measure a local server and its real parser worker over HTTP, without deployment."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from http.client import RemoteDisconnected
import json
import os
from pathlib import Path
import platform
import socket
import subprocess
import sys
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import psutil

ROOT = Path(__file__).resolve().parents[1]
MIB = 1024**2


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]

    def request(path, method="GET", payload=None, headers=None):
        headers = dict(headers or {})
        if isinstance(payload, dict):
            payload = json.dumps(payload).encode()
            headers["Content-Type"] = "application/json"
        try:
            with urlopen(Request(f"http://127.0.0.1:{port}{path}", data=payload, headers=headers, method=method), timeout=15) as reply:
                return reply.status, json.load(reply)
        except HTTPError as err:
            return err.code, json.load(err)

    env = {**os.environ, "PORT": str(port), "HOST": "127.0.0.1", "FLASK_DEBUG": "0",
           "STRUCTURA_PULSE_ENABLED": "0", "HF_HUB_OFFLINE": "1"}
    started = time.perf_counter()
    with args.output.with_suffix(".server.log").open("w", encoding="utf-8") as log:
        server = subprocess.Popen([sys.executable, "server.py"], cwd=ROOT, env=env, stdout=log, stderr=log)
    process = psutil.Process(server.pid)
    stop = threading.Event()
    peak = {"server_mib": 0, "workers_mib": 0, "process_tree_mib": 0}

    def watch():
        while not stop.is_set():
            try:
                server_rss = process.memory_info().rss / MIB
                child_rss = 0
                for child in process.children(recursive=True):
                    try:
                        child_rss += child.memory_info().rss / MIB
                    except psutil.Error:
                        continue
                for key, value in zip(peak, (server_rss, child_rss, server_rss + child_rss)):
                    peak[key] = max(peak[key], value)
            except psutil.Error:
                return
            stop.wait(0.04)

    watcher = threading.Thread(target=watch, daemon=True)
    watcher.start()
    report = {"platform": platform.platform(), "python": platform.python_version(), "measurements": {}}
    results = report["measurements"]
    sample = {"text": "The spillway registered 0.4500 kPa upstream. The observed shift may reflect an offset.",
              "template_id": "general", "mode": "native"}
    large = {**sample, "text": "\n\n".join(
        f"Station {i} registered {i / 7:.4f} kPa at the lower gate. Readings were collected after two minutes of equilibration."
        for i in range(1, 601))}
    def timed(fn):
        before = time.perf_counter()
        result = fn()
        return result, round(1000 * (time.perf_counter() - before))

    def launch(data):
        return request("/api/jobs/structure", "POST", data)

    def job_route(job, action):
        return f'/api/jobs/{job["id"]}/{action}', {"X-Job-Token": job["token"]}

    def await_job(job, deadline=105):
        status_path, token = job_route(job, "status")
        end = time.monotonic() + deadline
        while time.monotonic() < end:
            _, status = request(status_path, headers=token)
            if status["state"] in ("ready", "failed", "cancelled"):
                record = {k: status.get(k) for k in ("state", "elapsed_ms", "code")}
                record["worker_peak_mib"] = round(status["peak_rss_bytes"] / MIB, 1)
                if status["state"] == "ready":
                    path, token = job_route(job, "result")
                    code, result = request(path, headers=token)
                    record.update(status=code, blocks=len(result.get("blocks") or []),
                                  source_accounted=result.get("all_blocks_accounted"),
                                  backend=next((b.get("classification_backend") for b in result.get("sdi", {}).get("blocks", [])
                                                if b.get("classification_backend")), None))
                return record
            time.sleep(0.13)
        raise TimeoutError("Benchmark poll window expired")

    def full_job(data):
        code, job = launch(data)
        if code != 202:
            return {"admission_status": code}
        return await_job(job)

    try:
        while True:
            try:
                code, health = request("/api/health")
                break
            except (URLError, RemoteDisconnected):
                if time.perf_counter() - started > 30 or server.poll() is not None:
                    raise
                time.sleep(.06)
        results["cold_start"] = {"status": code, "ms": round(1000 * (time.perf_counter() - started)),
                                 "pulse_enabled": health.get("pulse", {}).get("enabled")}
        for key, workload in (("cold_structure", sample), ("warm_structure", sample),
                              ("large_600_paragraphs", large)):
            results[key], results[key + "_wall_ms"] = timed(lambda: full_job(workload))
        with ThreadPoolExecutor(max_workers=2) as pool:
            replies = list(pool.map(launch, [large, large]))
        results["concurrent_admission"] = sorted(code for code, _ in replies)
        for code, job in replies:
            if code == 202:
                path, token = job_route(job, "status")
                started_cancel = time.perf_counter()
                results["cancel_http"] = request(path, method="DELETE", headers=token)[0]
                results["cancel_result"] = await_job(job)
                retry_end = time.monotonic() + 12
                while time.monotonic() < retry_end:
                    retry_code, retry = launch(sample)
                    if retry_code == 202:
                        results["cancel_retry_admission_ms"] = round((time.perf_counter() - started_cancel) * 1000)
                        results["after_cancel"] = await_job(retry)
                        break
                    time.sleep(0.08)
        boundary = "structura-bench"
        headers = {"Content-Type": f"multipart/form-data; boundary={boundary}"}
        body = (f'--{boundary}\r\nContent-Disposition: form-data; name="files"; filename="broken.pdf"\r\n'
                "Content-Type: application/pdf\r\n\r\n%PDF-corrupted\r\n" + f"--{boundary}--\r\n").encode()
        bad_code, bad = request("/api/jobs/upload", "POST", body, headers)
        results["corrupt_import"] = await_job(bad) if bad_code == 202 else {"status": bad_code}
        results["after_corrupt_import"] = full_job(sample)
    finally:
        stop.set()
        watcher.join(timeout=2)
        for child in process.children(recursive=True):
            try:
                child.kill()
            except psutil.Error:
                pass
        server.terminate()
        server.wait(timeout=10)
        report["sampled_peak_rss_mib"] = {key: round(value, 1) for key, value in peak.items()}
        args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
