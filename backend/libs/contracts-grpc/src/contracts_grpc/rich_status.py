from collections.abc import Iterable

from google.protobuf.message import DecodeError
from google.rpc import error_details_pb2, status_pb2

STATUS_DETAILS_KEY = "grpc-status-details-bin"


def encode_error_info(code: int, reason: str, *, domain: str) -> bytes:
    status = status_pb2.Status(code=code, message=reason)
    status.details.add().Pack(error_details_pb2.ErrorInfo(reason=reason, domain=domain))
    return status.SerializeToString()


def read_error_reason(
    metadata: Iterable[tuple[str, str | bytes]], *, domain: str
) -> str | None:
    for key, value in metadata:
        if key != STATUS_DETAILS_KEY or not isinstance(value, bytes):
            continue
        try:
            status = status_pb2.Status.FromString(value)
            for packed in status.details:
                detail = error_details_pb2.ErrorInfo()
                if packed.Unpack(detail) and detail.domain == domain:
                    return detail.reason
        except DecodeError:
            return None
    return None
