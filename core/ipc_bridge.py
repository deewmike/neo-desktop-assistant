import asyncio
import logging

from queue import Empty, Full

from core.events import Event, EventType
from core.event_bus import EventBus


class IPCBridge:

    def __init__(
        self,
        event_bus: EventBus,
        incoming_queue
    ):

        self.event_bus = event_bus
        self.incoming_queue = incoming_queue

        self.workers = {}
        self.tasks = []

        self.running = False

        self.logger = logging.getLogger("IPCBridge")

    def register_worker(
        self,
        name,
        outgoing_queue,
        event_types
    ):

        if self.running:
            raise RuntimeError("Bridge già avviato")

        if name in self.workers:
            raise ValueError(f"Worker duplicato: {name}")

        self.workers[name] = {
            "queue": outgoing_queue,
            "event_types": event_types
        }

    async def receive_from_workers(self):

        while self.running:

            try:

                event = await asyncio.to_thread(
                    self.incoming_queue.get,
                    True,
                    0.1
                )

                if isinstance(event, Event):

                    await self.event_bus.publish(event)

            except Empty:

                continue

            except (EOFError, OSError, ValueError):
                await self._fail('ricezione')
                return

    async def _fail(self, stage):
        if not self.running:
            return
        self.running = False
        self.logger.error('Canale IPC chiuso durante %s', stage)
        if not self.event_bus.closed:
            await self.event_bus.publish(Event(EventType.ERROR, 'IPCBridge', {'stage': stage}))

    async def send_to_worker(self, name):

        worker = self.workers[name]

        subscription = self.event_bus.subscribe(
            *worker["event_types"]
        )

        try:

            while self.running:

                event = await subscription.get()

                while self.running:

                    try:

                        await asyncio.to_thread(
                            worker["queue"].put,
                            event,
                            True,
                            0.1
                        )

                        break

                    except Full:

                        await asyncio.sleep(0.01)
                    except (EOFError, OSError, ValueError):
                        await self._fail('invio')
                        return

        finally:

            self.event_bus.unsubscribe(subscription)

    async def start(self):

        if self.running:
            return

        self.running = True

        self.tasks.append(
            asyncio.create_task(
                self.receive_from_workers()
            )
        )

        for name in self.workers:

            self.tasks.append(
                asyncio.create_task(
                    self.send_to_worker(name)
                )
            )

        await asyncio.sleep(0)

        self.logger.info("IPC Bridge avviato")

    async def stop(self):

        self.running = False

        for task in self.tasks:

            task.cancel()

        await asyncio.gather(
            *self.tasks,
            return_exceptions=True
        )

        self.tasks.clear()

        self.logger.info("IPC Bridge terminato")