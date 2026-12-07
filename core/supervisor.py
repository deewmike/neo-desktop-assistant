import multiprocessing as mp
import asyncio
import logging
import time

from dataclasses import dataclass
from typing import Callable, Any


@dataclass
class ProcessConfig:

    name: str
    target: Callable
    args: tuple[Any, ...] = ()
    auto_restart: bool = True
    max_restarts: int = 5


class ProcessSupervisor:

    def __init__(self):

        self.ctx = mp.get_context("spawn")

        self.processes = {}
        self.configs = {}
        self.restart_counts = {}
        self.reaped = set()

        self.stop_event = self.ctx.Event()
        self.running = False

        self.logger = logging.getLogger("Supervisor")

    def register(self, config: ProcessConfig):

        if config.name in self.configs:
            raise ValueError(
                f"Processo già registrato: {config.name}"
            )

        self.configs[config.name] = config
        self.restart_counts[config.name] = 0

    def start_process(self, name):

        current = self.processes.get(name)

        if current and current.is_alive():
            return

        config = self.configs[name]

        process = self.ctx.Process(
            name=config.name,
            target=config.target,
            args=(self.stop_event, *config.args),
            daemon=False
        )

        process.start()

        self.processes[name] = process
        self.reaped.discard(name)

        self.logger.info(
            f"{name} avviato | PID: {process.pid}"
        )

    def start_all(self):

        self.stop_event.clear()
        self.running = True

        for name in self.configs:
            self.start_process(name)

    async def monitor(self):

        while self.running:

            for name, process in list(
                self.processes.items()
            ):

                if name in self.reaped or process.is_alive():
                    continue

                process.join()
                self.reaped.add(name)

                config = self.configs[name]
                exit_code = process.exitcode

                if exit_code == 0:
                    continue

                self.logger.warning(
                    f"{name} terminato | "
                    f"Exit code: {exit_code}"
                )

                if not config.auto_restart:
                    continue

                if (
                    self.restart_counts[name]
                    >= config.max_restarts
                ):
                    continue

                self.restart_counts[name] += 1

                self.logger.info(
                    f"Riavvio {name} | "
                    f"Tentativo: "
                    f"{self.restart_counts[name]}"
                )

                self.start_process(name)

            await asyncio.sleep(1)

    def get_status(self):

        return {
            name: {
                "pid": process.pid,
                "alive": process.is_alive(),
                "exit_code": process.exitcode,
                "restarts": self.restart_counts[name]
            }
            for name, process in self.processes.items()
        }

    def shutdown(self, timeout=5):

        self.running = False
        self.stop_event.set()

        deadline = time.monotonic() + timeout

        for process in self.processes.values():

            remaining = max(
                0, deadline - time.monotonic()
            )

            process.join(timeout=remaining)

        for process in self.processes.values():

            if process.is_alive():
                process.terminate()
                process.join(timeout=1)

            if process.is_alive():
                process.kill()
                process.join()

        self.logger.info("Tutti i processi terminati")
