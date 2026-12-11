from collections.abc import Iterable, Sequence


def next_retry_stage(
    death_queue_names: Iterable[object], retry_queues: Sequence[str]
) -> int:
    """Advance past the furthest retry queue recorded by the broker."""
    furthest = -1
    for name in death_queue_names:
        if isinstance(name, str) and name in retry_queues:
            furthest = max(furthest, retry_queues.index(name))
    return furthest + 1
