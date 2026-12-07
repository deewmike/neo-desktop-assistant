from enum import Enum
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4
import time


class EventType(str, Enum):

    # Sistema
    SYSTEM_START = "system.start"
    SYSTEM_STOP = "system.stop"
    ERROR = "system.error"

    # Processi
    WORKER_READY = "worker.ready"
    HEARTBEAT = "worker.heartbeat"
    WORKER_STOPPED = "worker.stopped"

    # Utente
    USER_REQUEST = "user.request"
    INTERRUPT = "user.interrupt"

    # Intelligenza artificiale
    LLM_TOKEN = "llm.token"
    LLM_COMPLETED = "llm.completed"
    ROUTE_SELECTED = "llm.route_selected"

    # Strumenti
    TOOL_REQUEST = "tool.request"
    TOOL_RESULT = "tool.result"
    TOOL_STARTED = "tool.started"
    TOOL_FINISHED = "tool.finished"

    # Audio
    WAKE_WORD = "audio.wake_word"
    WAKE_READY = "audio.wake_ready"
    SPEECH_STARTED = "audio.speech_started"
    SPEECH_ENDED = "audio.speech_ended"
    SPEAK_REQUEST = "audio.speak_request"
    SPEAK_STARTED = "audio.speak_started"
    SPEAK_ENDED = "audio.speak_ended"
    SPEAK_COMPLETED = "audio.speak_completed"

    # Interfaccia grafica
    RENDER_REQUEST = "ui.render_request"
    RENDER_COMPLETED = "ui.render_completed"

    # Visione
    VISION_REQUEST = "vision.request"
    VISION_RESULT = "vision.result"
    GESTURE_DETECTED = "vision.gesture"

    # Hardware
    HARDWARE_COMMAND = "hardware.command"
    HARDWARE_STATUS = "hardware.status"


@dataclass(frozen=True)
class Event:

    type: EventType
    source: str

    payload: dict[str, Any] = field(
        default_factory=dict
    )

    request_id: str | None = None

    event_id: str = field(
        default_factory=lambda: str(uuid4())
    )

    timestamp: float = field(
        default_factory=time.time
    )