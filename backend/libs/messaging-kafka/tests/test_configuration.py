import ssl

import pytest

from messaging_kafka.outbox import kafka_broker


def test_production_requires_tls() -> None:
    with pytest.raises(ValueError, match="Kafka requires TLS"):
        kafka_broker("broker:9092", "", production=True, allow_plaintext=True)


def test_secure_broker_checks_peer_hostname() -> None:
    broker = kafka_broker("broker:9092", "", production=True, allow_plaintext=False)
    assert broker["security_protocol"] == "SSL"
    context = broker["ssl_context"]
    assert context is not None
    assert context.check_hostname
    assert context.verify_mode is ssl.CERT_REQUIRED
