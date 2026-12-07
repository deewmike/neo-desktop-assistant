import asyncio
import logging

from uuid import uuid4

from core.supervisor import (
    ProcessSupervisor,
    ProcessConfig
)

from core.event_bus import EventBus
from core.ipc_bridge import IPCBridge
from core.events import Event, EventType

from workers.test_worker import test_worker


async def main():

    logging.basicConfig(level=logging.INFO)

    supervisor = ProcessSupervisor()
    bus = EventBus()

    incoming = supervisor.ctx.Queue()
    tts_queue = supervisor.ctx.Queue()

    bridge = IPCBridge(bus, incoming)

    bridge.register_worker(
        name="TTS",
        outgoing_queue=tts_queue,
        event_types=[EventType.SPEAK_REQUEST]
    )

    supervisor.register(
        ProcessConfig(
            name="TTS",
            target=test_worker,
            args=(tts_queue, incoming)
        )
    )

    ready = bus.subscribe(EventType.WORKER_READY)

    completed = bus.subscribe(
        EventType.SPEAK_COMPLETED
    )

    monitor_task = None

    try:

        await bridge.start()

        supervisor.start_all()

        monitor_task = asyncio.create_task(
            supervisor.monitor()
        )

        await asyncio.wait_for(
            ready.get(),
            timeout=10
        )

        request_id = str(uuid4())

        await bus.publish(
            Event(
                type=EventType.SPEAK_REQUEST,
                source="Orchestrator",
                payload={
                    "text": "Ciao, sono NEO."
                },
                request_id=request_id
            )
        )

        result = await asyncio.wait_for(
            completed.get(),
            timeout=5
        )

        assert result.request_id == request_id

        print("TEST COMPLETATO CON SUCCESSO")

    finally:

        await bridge.stop()

        supervisor.running = False

        if monitor_task:

            monitor_task.cancel()

            await asyncio.gather(
                monitor_task,
                return_exceptions=True
            )

        await asyncio.to_thread(
            supervisor.shutdown
        )

        bus.close()

        for queue in (incoming, tts_queue):

            queue.close()
            queue.join_thread()


if __name__ == "__main__":
    asyncio.run(main())