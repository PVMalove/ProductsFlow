"""Opt-in OTLP metrics for processes without an HTTP exporter."""

import logging
import os

from opentelemetry import metrics
from opentelemetry.exporter.otlp.proto.grpc.metric_exporter import OTLPMetricExporter
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk.resources import Resource

logger = logging.getLogger(__name__)


def build_meter_provider(
    service_name: str, *, endpoint: str, interval_ms: int = 15_000
) -> MeterProvider:
    reader = PeriodicExportingMetricReader(
        OTLPMetricExporter(endpoint=endpoint, timeout=5),
        export_interval_millis=interval_ms,
        export_timeout_millis=5000,
    )
    return MeterProvider(
        resource=Resource.create({"service.name": service_name}),
        metric_readers=(reader,),
    )


def configure_metrics(service_name: str) -> None:
    endpoint = os.getenv("OTEL_EXPORTER_OTLP_METRICS_ENDPOINT") or os.getenv(
        "OTEL_EXPORTER_OTLP_ENDPOINT"
    )
    if not endpoint or metrics.get_meter_provider().__class__.__name__ not in {
        "_ProxyMeterProvider",
        "ProxyMeterProvider",
    }:
        return
    try:
        metrics.set_meter_provider(
            build_meter_provider(service_name, endpoint=endpoint)
        )
    except Exception:
        logger.warning(
            "OpenTelemetry metrics are unavailable; continuing without export"
        )
