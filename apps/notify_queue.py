"""Helpers for notify_mobiles: night and daytime, critical payload and the file with waiting messages.

This is a module, not an app. Do not add it to apps.yaml.

@Pythm / https://github.com/Pythm
"""

__version__ = "0.1.0"

import json
import os
from datetime import datetime, time, timedelta, timezone

DELIVER = ('now', 'morning', 'daytime')

# iOS reads push, Android the rest
CRITICAL_DATA = {
    'push': {
        'sound': {'name': 'default', 'critical': 1, 'volume': 1.0},
        'interruption-level': 'critical',
    },
    'ttl': 0,
    'priority': 'high',
    'channel': 'alarm_stream',
}


def merge_critical(data: dict, defaults: dict = CRITICAL_DATA) -> dict:
    """Return data with the critical payload added. Values already in data win."""
    merged = dict(data)
    for key, value in defaults.items():
        if key not in merged:
            merged[key] = merge_critical({}, value) if isinstance(value, dict) else value
        elif isinstance(value, dict) and isinstance(merged[key], dict):
            merged[key] = merge_critical(merged[key], value)
    return merged


def parse_clock(value) -> time:
    """Clock time from YAML: 'HH:MM', 'HH:MM:SS', or the number YAML makes of an unquoted time."""
    if isinstance(value, bool):
        raise ValueError(f"not a clock time: {value}")
    if isinstance(value, int):
        # Unquoted 22:00 is read as 1320 (minutes) and 22:00:00 as 79200 (seconds)
        seconds = value * 60 if value < 1440 else value
        if not 0 <= seconds < 86400:
            raise ValueError(f"not a clock time: {value}")
        return time(seconds // 3600, seconds % 3600 // 60, seconds % 60)
    parts = [int(part) for part in str(value).strip().split(':')]
    if len(parts) not in (2, 3):
        raise ValueError(f"not a clock time: {value}")
    return time(*parts)


def to_iso(moment: datetime | None) -> str | None:
    return None if moment is None else moment.isoformat(timespec='seconds')


def from_iso(text: str | None) -> datetime | None:
    return None if text is None else datetime.fromisoformat(text).astimezone(timezone.utc)


class HouseClock:
    """Knows if the house is in night or daytime. All datetimes in and out are UTC.

    The house modes decide. Until a night mode is seen, and while the house is away, the night is the
    clock window night_start to daytime_start.
    """

    def __init__(self, tz, daytime_start: time, night_start: time) -> None:
        self.tz = tz
        self.daytime_start = daytime_start
        self.night_start = night_start
        self.away = False  # The last house mode was away
        self.night_since: datetime | None = None  # Start of the last night, kept when it is over. None: no night mode yet
        self.night_ended = True  # The last night was ended by a house mode

    def _at(self, day, clock: time) -> datetime:
        naive = datetime.combine(day, clock)
        local = self.tz.localize(naive) if hasattr(self.tz, 'localize') else naive.replace(tzinfo=self.tz)
        return local.astimezone(timezone.utc)

    def _last(self, clock: time, now: datetime) -> datetime:
        """Latest occurrence of a clock time, now included."""
        day = now.astimezone(self.tz).date()
        moment = self._at(day, clock)
        return moment if moment <= now else self._at(day - timedelta(days=1), clock)

    def next_daytime(self, moment: datetime) -> datetime:
        """First daytime_start after the moment."""
        day = moment.astimezone(self.tz).date()
        start = self._at(day, self.daytime_start)
        return start if start > moment else self._at(day + timedelta(days=1), self.daytime_start)

    def _clock_night(self, now: datetime) -> bool:
        return self._last(self.night_start, now) > self._last(self.daytime_start, now)

    def _clock_decides(self) -> bool:
        return self.away or self.night_since is None

    def is_night(self, now: datetime) -> bool:
        if self._clock_decides():
            return self._clock_night(now)
        return not self.night_ended and self.next_daytime(self.night_since) > now

    def is_daytime(self, now: datetime) -> bool:
        """From daytime_start until the house enters night."""
        if self._clock_decides():
            return not self._clock_night(now)
        return self.night_since < self._last(self.daytime_start, now)

    def time_is_right(self, deliver: str, now: datetime) -> bool:
        if deliver == 'morning':
            return not self.is_night(now)
        if deliver == 'daytime':
            return self.is_daytime(now)
        return True

    def house_mode(self, night: bool, now: datetime) -> bool:
        """A house mode other than away has arrived. Returns True when something changed."""
        if self.night_since is None and not night:
            self.away = False
            return False  # The clock decides until the first night mode
        before = self.dump()
        in_night = self.is_night(now)
        if in_night and self._clock_decides():
            # The night of the clock goes on as a night of the house. Without this, morning mode
            # before daytime_start would look like daytime
            self.night_since = self._last(self.night_start, now)
            self.night_ended = False
        self.away = False
        if not night:
            self.night_ended = True
        elif not in_night:
            self.night_since = now
            self.night_ended = False
        return self.dump() != before

    def away_mode(self) -> bool:
        """Away mode has arrived. Returns True when something changed."""
        before = self.dump()
        self.away = True
        return self.dump() != before

    def dump(self) -> dict | None:
        if self.night_since is None:
            return None
        return {'night_since': to_iso(self.night_since), 'night_ended': self.night_ended, 'away': self.away}

    def load(self, stored: dict | None) -> None:
        if not stored:
            return
        self.night_since = from_iso(stored['night_since'])
        self.night_ended = bool(stored['night_ended'])
        self.away = bool(stored.get('away', False))


def read_json(path: str) -> dict:
    """Content of the file, or an empty dict when there is no file yet."""
    try:
        with open(path, encoding='utf-8') as file:
            content = json.load(file)
    except FileNotFoundError:
        return {}
    if not isinstance(content, dict):
        raise ValueError('not a JSON object')
    return content


def write_json(path: str, content: dict) -> None:
    """Write to a temporary file first, so a stop in the middle does not leave half a file."""
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    temporary = f'{path}.tmp'
    with open(temporary, 'w', encoding='utf-8') as file:
        json.dump(content, file, ensure_ascii=False, indent=2, default=str)
    os.replace(temporary, path)
