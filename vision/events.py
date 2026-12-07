from enum import Enum


class VisionEventType(str, Enum):
    HAND_STATE = 'vision.hand_state'
    PRESENCE_CHANGED = 'vision.presence_changed'
    ACTION_RESULT = 'vision.action_result'
    # Confirmed gestures use the existing core.events.EventType.GESTURE_DETECTED.
