from queue import Empty

from core.events import Event, EventType


def test_worker(
    stop_event,
    input_queue,
    output_queue
):

    output_queue.put(
        Event(
            type=EventType.WORKER_READY,
            source="TTS"
        )
    )

    while not stop_event.is_set():

        try:

            event = input_queue.get(timeout=0.1)

        except Empty:

            continue

        if event.type == EventType.SPEAK_REQUEST:

            text = event.payload["text"]

            print(f"[TTS WORKER] {text}", flush=True)

            output_queue.put(
                Event(
                    type=EventType.SPEAK_COMPLETED,
                    source="TTS",
                    request_id=event.request_id
                )
            )