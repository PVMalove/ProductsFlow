import json
from dataclasses import replace
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from messaging_kafka.codec import KafkaEnvelope, deterministic_outbox_event_id
from order_contracts.saga import ALLOCATED_EVENT_TYPE, RESERVED_EVENT_TYPE

from hosts.saga_worker.commands.inbox import INVENTORY_SOURCE
from hosts.saga_worker.kafka_replies import parse_reply


def test_matching_outbox_id_reuses_the_rabbit_inbox_key() -> None:
    order_id = uuid4()
    event_id = deterministic_outbox_event_id(42, order_id, RESERVED_EVENT_TYPE)
    envelope = KafkaEnvelope(
        event_id,
        RESERVED_EVENT_TYPE,
        str(order_id),
        json.dumps({"outbox_id": 42, "confirmed_product_ids": [str(uuid4())]}),
        datetime.now(UTC),
    )
    reply = parse_reply(envelope, "success")
    assert reply is not None
    source, event, message_id = reply
    assert source == INVENTORY_SOURCE and event.order_id == order_id
    assert message_id == 42

    independent_id = uuid4()
    independent_reply = parse_reply(
        replace(envelope, event_id=independent_id), "success"
    )
    assert independent_reply is not None and independent_reply[2] == independent_id


def test_kafka_reply_rejects_another_order_in_the_payload() -> None:
    envelope = KafkaEnvelope(
        uuid4(),
        ALLOCATED_EVENT_TYPE,
        str(uuid4()),
        json.dumps({"order_id": str(uuid4())}),
        datetime.now(UTC),
    )
    with pytest.raises(ValueError, match="payload differ"):
        parse_reply(envelope, "success")
