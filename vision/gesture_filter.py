from dataclasses import dataclass

GESTURES = frozenset({'Open_Palm','Closed_Fist','Thumb_Up','Thumb_Down','Victory','Pointing_Up','ILoveYou'})


@dataclass(frozen=True)
class GestureUpdate:
    state: str
    confirmed: bool = False


class GestureFilter:
    """One action per hold; stable neutral/no-hand release required before rearming."""
    def __init__(self, confidence=.8, hold=.4, release=.25, cooldown=1.5, max_gap=.5):
        self.confidence, self.hold, self.release, self.cooldown = confidence, hold, release, cooldown
        self.max_gap = max_gap
        self.candidate = None
        self.since = 0.0
        self.latched = False
        self.neutral_since = None
        self.last_action = float('-inf')
        self.last_frame = None

    def update(self, now, gesture, confidence, hand_present, handedness='Unknown'):
        if self.last_frame is not None and now - self.last_frame > self.max_gap:
            self.candidate = None
            self.neutral_since = None
        self.last_frame = now
        valid = hand_present and gesture in GESTURES and confidence >= self.confidence
        if self.latched:
            if not valid:
                if self.neutral_since is None:
                    self.neutral_since = now
                if now - self.neutral_since >= self.release:
                    self.latched = False
                    self.candidate = None
                    return GestureUpdate('HAND_DETECTED' if hand_present else 'NO_HAND')
            else:
                self.neutral_since = None
            return GestureUpdate('WAIT_RELEASE')
        if not valid:
            self.candidate = None
            return GestureUpdate('HAND_DETECTED' if hand_present else 'NO_HAND')
        key = (gesture, handedness)
        if key != self.candidate:
            self.candidate, self.since = key, now
        if now - self.since >= self.hold and now - self.last_action >= self.cooldown:
            self.latched = True
            self.neutral_since = None
            self.last_action = now
            return GestureUpdate('GESTURE_CONFIRMED', True)
        return GestureUpdate('GESTURE_CANDIDATE')
