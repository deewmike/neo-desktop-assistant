from abc import ABC, abstractmethod


class ActionExecutor(ABC):
    @abstractmethod
    async def execute(self, action, parameters):
        """Execute a registered action on a specific target, return descriptive result."""
