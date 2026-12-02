"""bookOS UI key helpers (pure logic, tested in linux/tests/test_bookos_keys.py)."""


class HomeTap:
    """Home acts on RELEASE, and only for a tap.

    Holding Home >= `long_press` s records a voice note (bookosd), so the UI must
    stay where it is; a quicker press-and-release is the usual Home.
    GTK repeats key-press while a key is held: the hold counts from the first.
    """

    def __init__(self, long_press=0.5):
        self.long_press = long_press
        self.down_at = None

    def press(self, now):
        if self.down_at is None:
            self.down_at = now
        return False

    def release(self, now):
        if self.down_at is None:
            return False
        held, self.down_at = now - self.down_at, None
        return held < self.long_press
