"""OpenTelemetry instruments matching the Support worker contracts."""

from opentelemetry import metrics

_voice = metrics.get_meter("ProductsFlow.Support.VoiceWorker", "1.0.0")
_voice_jobs = _voice.create_counter("support.voice.jobs", unit="{job}")
_voice_duration = _voice.create_histogram("support.voice.duration_ms", unit="ms")

_ticket = metrics.get_meter("ProductsFlow.Support.TicketWorker", "1.0.0")
_published = _ticket.create_counter("support.outbox.published", unit="{message}")
_rescheduled = _ticket.create_counter("support.outbox.rescheduled", unit="{message}")

_telegram = metrics.get_meter("ProductsFlow.Support.TelegramWorker", "1.0.0")
telegram_updates = _telegram.create_counter("support.telegram.updates", unit="{update}")
telegram_notifications = _telegram.create_counter(
    "support.telegram.notifications_sent", unit="{notification}"
)


def record_voice(*, success: bool, elapsed_ms: float) -> None:
    tags = {"outcome": "success" if success else "error"}
    _voice_jobs.add(1, tags)
    _voice_duration.record(elapsed_ms, tags)


def record_outbox(published: int, rescheduled: int) -> None:
    if published:
        _published.add(published)
    if rescheduled:
        _rescheduled.add(rescheduled)
