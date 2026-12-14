from concurrent.futures import ThreadPoolExecutor
from queue import Queue

import grpc  # type: ignore[import-untyped]
from opentelemetry.proto.collector.metrics.v1.metrics_service_pb2 import (
    ExportMetricsServiceRequest,
    ExportMetricsServiceResponse,
)

from observability_core.metrics import build_meter_provider


def test_meter_provider_exports_metrics_to_a_grpc_collector() -> None:
    observed: Queue[ExportMetricsServiceRequest] = Queue()

    def receive(
        request: ExportMetricsServiceRequest, _context: grpc.ServicerContext
    ) -> ExportMetricsServiceResponse:
        observed.put(request)
        return ExportMetricsServiceResponse()

    with ThreadPoolExecutor(max_workers=1) as executor:
        server = grpc.server(executor)
        server.add_generic_rpc_handlers(
            (
                grpc.method_handlers_generic_handler(
                    "opentelemetry.proto.collector.metrics.v1.MetricsService",
                    {
                        "Export": grpc.unary_unary_rpc_method_handler(
                            receive,
                            request_deserializer=ExportMetricsServiceRequest.FromString,
                            response_serializer=ExportMetricsServiceResponse.SerializeToString,
                        )
                    },
                ),
            )
        )
        port = server.add_insecure_port("127.0.0.1:0")
        server.start()
        provider = build_meter_provider(
            "order-kafka-outbox-worker", endpoint=f"http://127.0.0.1:{port}"
        )
        try:
            meter = provider.get_meter("ProductsFlow.Order.Kafka")
            meter.create_counter("order.kafka.produced").add(1, {"outcome": "success"})
            assert provider.force_flush(timeout_millis=2000)
            packet = observed.get(timeout=2).resource_metrics[0]
            assert any(
                item.key == "service.name"
                and item.value.string_value == "order-kafka-outbox-worker"
                for item in packet.resource.attributes
            )
            metric = packet.scope_metrics[0].metrics[0]
            assert metric.name == "order.kafka.produced"
            assert metric.sum.data_points[0].as_int == 1
        finally:
            provider.shutdown()
            server.stop(0).wait()
