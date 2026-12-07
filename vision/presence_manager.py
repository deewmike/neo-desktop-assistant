class PresenceManager:
    """Debounce face visibility, not identity or seated posture."""
    def __init__(self, present_delay=1.0, absent_delay=5.0, max_gap=1.0):
        self.present_delay, self.absent_delay = present_delay, absent_delay
        self.max_gap = max_gap
        self.state = 'UNKNOWN'
        self.candidate = None
        self.since = 0.0
        self.last = None

    def update(self, now, visible):
        wanted = 'PRESENT' if visible else 'ABSENT'
        if wanted != self.candidate or (self.last is not None and now-self.last > self.max_gap):
            self.candidate, self.since = wanted, now
        self.last = now
        delay = self.present_delay if visible else self.absent_delay
        if wanted != self.state and now - self.since >= delay:
            self.state = wanted
            return wanted
        return None
