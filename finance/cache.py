import asyncio
import time
from datetime import datetime, timezone

from .adapter import FinanceError


class SnapshotCache:
    def __init__(self, max_entries=64, clock=time.monotonic):
        self.max_entries = max_entries
        self.clock = clock
        self.entries = {}
        self.pending = {}
        self.generation = 0

    async def get(self, key, ttl, fetch, *, refresh=False):
        now = self.clock()
        for expired in [item for item, entry in self.entries.items() if entry[0] <= now]:
            del self.entries[expired]
        if not refresh and key in self.entries:
            return self.entries[key][1]
        generation = self.generation
        task = self.pending.get(key)
        if task is None:
            async def load():
                try:
                    value = await fetch()
                    if generation != self.generation:
                        raise FinanceError('disconnected')
                    result = {'data': value, 'as_of': datetime.now(timezone.utc).isoformat()}
                    if ttl:
                        self.entries.pop(key, None)
                        if len(self.entries) >= self.max_entries:
                            del self.entries[next(iter(self.entries))]
                        self.entries[key] = (self.clock() + ttl, result)
                    return result
                finally:
                    if self.pending.get(key) is asyncio.current_task():
                        self.pending.pop(key, None)
            task = asyncio.create_task(load())
            # A request cancelled by the browser may leave a shared load running.
            task.add_done_callback(lambda done: None if done.cancelled() else done.exception())
            self.pending[key] = task
        try:
            result = await asyncio.shield(task)
        except asyncio.CancelledError:
            if task.cancelled() and generation != self.generation:
                raise FinanceError('disconnected') from None
            raise
        if generation != self.generation:
            raise FinanceError('disconnected')
        return result

    def clear(self):
        self.generation += 1
        self.entries.clear()
        for task in self.pending.values():
            task.cancel()
        self.pending.clear()
