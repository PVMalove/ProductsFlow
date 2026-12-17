"""Instrumentation for the isolated benchmark process, never installed in the API."""

import cProfile
import gc
import io
import logging
import os
import pstats
import time
import tracemalloc
from pathlib import Path

import uvicorn
from core.container import build_container
from dependency_injector import providers
from hosts.http_api.main import create_app
from infrastructure.settings import settings


class AnonymousOnly:
    async def preload(self):
        pass


def counters():
    status = Path("/proc/self/status").read_text().splitlines()
    rss = next(int(s.split()[1]) for s in status if s.startswith("VmRSS:"))
    network = Path("/proc/net/dev").read_text().splitlines()
    interfaces = [
        line.split(":")[1].split()
        for line in network
        if ":" in line and "lo:" not in line
    ]
    tcp = [
        line.split()[1:]
        for line in Path("/proc/net/snmp").read_text().splitlines()
        if line.startswith("Tcp:")
    ]
    stats = dict(zip(*tcp, strict=True))
    return dict(
        tcp_retransmits=int(stats["RetransSegs"]),
        tcp_connects=int(stats["ActiveOpens"]),
        tcp_accepts=int(stats["PassiveOpens"]),
        rss_kib=rss,
        cpu=time.process_time(),
        clock=time.monotonic(),
        rx=sum(int(row[0]) for row in interfaces),
        tx=sum(int(row[8]) for row in interfaces),
    )


class Measurement:
    def __init__(self):
        self.mode = os.environ.get("MODE", "normal")
        self.profile = cProfile.Profile()
        self.pauses = []
        self.samples = []

    def collect(self, phase, info):
        if phase == "start":
            self.started = time.perf_counter_ns()
        else:
            self.pauses.append(
                (
                    info["generation"],
                    (time.perf_counter_ns() - self.started) / 1e6,
                    info["collected"],
                )
            )

    async def sample(self):
        import asyncio

        while True:
            self.samples.append(counters()["rss_kib"])
            await asyncio.sleep(0.25)

    async def start(self):
        import asyncio

        gc.collect()
        self.pauses.clear()
        self.samples.clear()
        self.before = counters()
        self.task = asyncio.create_task(self.sample())
        gc.callbacks.append(self.collect)
        if self.mode == "cpu":
            self.profile.enable()
        if self.mode == "heap":
            tracemalloc.start()
        return True

    async def stop(self):
        self.profile.disable()
        gc.callbacks.remove(self.collect)
        self.task.cancel()
        after = counters()
        result = {key: after[key] - value for key, value in self.before.items()}
        result.update(
            rss_samples_kib=self.samples,
            rss_start=self.before["rss_kib"],
            rss_end=after["rss_kib"],
            rss_peak=max([after["rss_kib"], *self.samples]),
            gc_count=[sum(g == i for g, _, _ in self.pauses) for i in range(3)],
            gc_ms=sum(ms for _, ms, _ in self.pauses),
            gc_max_ms=max((ms for _, ms, _ in self.pauses), default=0),
            gc_collected=sum(n for _, _, n in self.pauses),
        )
        if self.mode == "cpu":
            stream = io.StringIO()
            stats = pstats.Stats(self.profile, stream=stream).strip_dirs()
            stats.sort_stats("tottime").print_stats(30)
            stats.sort_stats("cumtime").print_stats(60)
            result["profile"] = stream.getvalue()
        if self.mode == "heap":
            result["heap_bytes"] = tracemalloc.get_traced_memory()
            result["allocations"] = [
                str(s) for s in tracemalloc.take_snapshot().statistics("lineno")[:20]
            ]
            tracemalloc.stop()
        return result


if __name__ == "__main__":
    graph = build_container(settings)
    graph.identity.override(providers.Object(AnonymousOnly()))
    app = create_app(graph)
    meter = Measurement()
    app.add_api_route("/_bench/start", meter.start, methods=["POST"])
    app.add_api_route("/_bench/stop", meter.stop, methods=["POST"])
    logging.disable(logging.INFO)
    uvicorn.run(app, host="0.0.0.0", port=8000, access_log=False)
