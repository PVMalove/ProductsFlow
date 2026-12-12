from unittest.mock import AsyncMock, Mock

import pytest
from confluent_kafka import KafkaException

from messaging_kafka import consumer
from messaging_kafka.consumer import KafkaRecord, consume_cooperatively
from messaging_kafka.outbox import kafka_broker


@pytest.mark.parametrize("handler_fails", [False, True])
async def test_cooperative_consumer_commits_only_after_processing(
    monkeypatch: pytest.MonkeyPatch, handler_fails: bool
) -> None:
    message = Mock()
    message.topic.return_value = "replies"
    message.key.return_value = b"order"
    message.value.return_value = b"payload"
    message.headers.return_value = []
    message.timestamp.return_value = (1, 100)
    message.error.return_value = None

    driver = AsyncMock()
    driver.poll.side_effect = [message, KafkaException("rebalance")]
    factory = Mock(return_value=driver)
    monkeypatch.setattr(consumer, "AIOConsumer", factory)
    process = AsyncMock(side_effect=RuntimeError("database") if handler_fails else None)

    with pytest.raises(RuntimeError if handler_fails else ConnectionError):
        await consume_cooperatively(
            kafka_broker("localhost:9092", "", production=False, allow_plaintext=True),
            topic="replies",
            group_id="order-group",
            ca_file="",
            process=process,
        )

    config = factory.call_args.args[0]
    assert config["partition.assignment.strategy"] == "cooperative-sticky"
    assert not config["enable.auto.commit"] and not config["enable.auto.offset.store"]
    process.assert_awaited_once_with(
        KafkaRecord("replies", b"order", b"payload", [], 100)
    )
    if handler_fails:
        driver.commit.assert_not_awaited()
    else:
        driver.commit.assert_awaited_once_with(message=message, asynchronous=False)
    driver.close.assert_awaited_once()
