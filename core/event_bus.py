import asyncio
import logging

from collections import defaultdict

from core.events import Event, EventType


class EventBus:

    def __init__(self):

        self.logger = logging.getLogger("EventBus")

        self.subscribers = defaultdict(set)

        self.global_subscribers = set()

        self.closed = False

    def subscribe(
        self,
        *event_types: EventType
    ) -> asyncio.Queue:

        if self.closed:
            raise RuntimeError("Event Bus chiuso")

        queue = asyncio.Queue()

        if not event_types:

            self.global_subscribers.add(queue)

        else:

            for event_type in event_types:

                self.subscribers[event_type].add(queue)

        return queue

    def unsubscribe(self, queue: asyncio.Queue):

        self.global_subscribers.discard(queue)

        for subscribers in self.subscribers.values():

            subscribers.discard(queue)

    async def publish(self, event: Event):

        if self.closed:
            raise RuntimeError("Event Bus chiuso")

        targets = (
            self.subscribers[event.type]
            | self.global_subscribers
        )

        for queue in targets:

            queue.put_nowait(event)

        self.logger.debug(
            "%s | %s | Subscribers: %d",
            event.source,
            event.type.value,
            len(targets)
        )

    def close(self):

        self.closed = True

        self.subscribers.clear()

        self.global_subscribers.clear()