"""Notify mobiles and set mode with MODE_CHANGE from iOS app

@Pythm / https://github.com/Pythm
"""

__version__ = "0.4.0"

import math
import os
from collections import deque
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from threading import RLock
from typing import Set

from appdaemon import adbase as ad

from email_template import render_email
from mode_names import translations
from notify_queue import (
    DELIVER, HouseClock, from_iso, merge_critical, parse_clock, read_json, to_iso, write_json,
)

# Optional keys of a siri_message or notify_state_change entry that are passed on to send_notification
DELIVERY_KEYS = ('deliver', 'also_if_not_home', 'only_when_away', 'wait_until_home', 'max_wait_hours')

# A waiting message, in memory and in the JSON file
RECORD_KEYS = (
    'recipient', 'message', 'title', 'data', 'deliver', 'also_if_not_home', 'only_when_away', 'wait_until_home',
    'max_wait_hours', 'since', 'ready_at',
)
DATETIME_KEYS = ('since', 'ready_at')


class Notify_Mobiles(ad.ADBase):
    """AppDaemon component that forwards Home Assistant events to mobile devices."""

    def initialize(self) -> None:
        self.ADapi = self.get_ad_api()
        self.HASS_namespace = self.args.get('HASS_namespace', 'default')

        self.recipients = self.args.get('recipients') or []
        if not self.recipients:
            self.ADapi.log(f"{self.name}: No recipients configured. All notifications will be dropped.", level='WARNING')
        if 'email_config' in self.args:
            self.ADapi.log(
                f"{self.name}: email_config is not used. Set up SMTP in Home Assistant and use "
                "send_via: email with the SMTP notify entity as receiver.",
                level='WARNING'
            )
        # HTML layout for send_via: email. False sends plain text only
        self.email_html = bool(self.args.get('email_html', True))
        self.email_footer = bool(self.args.get('email_footer', True))
        # Language of the e-mail footer and the lang attribute, for example 'no'
        self.email_language = str(self.args.get('email_language', 'en'))

        self._warned = set()
        self._recipient_by_key = {}
        # Words that are messages. ios_event sends them on as modes too
        self._siri_words = {entry.get('message') for entry in self.args.get('siri_message') or []}
        self._check_recipients()
        self._setup_waiting()

        if 'siri_message' in self.args:
            self.siri_messages = self.args.get('siri_message', [])
            ios_event_name = self.args.get('ios_event', 'ios.lightwand-mode-change')
            self.ADapi.listen_event(self.ios_event, ios_event_name, namespace=self.HASS_namespace)

        for state_change in self.args.get('notify_state_change', []):
            self.ADapi.listen_state(
                self.stateChanged,
                state_change['sensor'],
                namespace=state_change.get('namespace', self.HASS_namespace),
                message=state_change,
            )

    def terminate(self) -> None:
        """Store what is waiting. The next start of the app reads it."""
        if not hasattr(self, '_lock'):
            return
        with self._lock:
            self._running = False
            self._take_requests()
            if self._dirty:
                self._save()

    # ------------------------------------------------------------------ #
    # Start
    # ------------------------------------------------------------------ #

    def _warn_once(self, key, text: str) -> None:
        if key not in self._warned:
            self._warned.add(key)
            self.ADapi.log(f"{self.name}: {text}", level='WARNING')

    def _check_recipients(self) -> None:
        """Warn about mistakes in recipients and give each of them a key for the stored messages."""
        for number, r in enumerate(self.recipients, start=1):
            person = r.get('person')
            if not person:
                self.ADapi.log(f"{self.name}: Recipient number {number} has no 'person'.", level='WARNING')
            if not r.get('receiver'):
                self.ADapi.log(
                    f"{self.name}: Recipient {person or number} has no 'receiver' and gets no notifications.",
                    level='WARNING'
                )
            tracker = r.get('tracker')
            if tracker and not self.ADapi.entity_exists(tracker, namespace=self.HASS_namespace):
                self.ADapi.log(
                    f"{self.name}: The tracker {tracker} of recipient {person or number} does not exist.",
                    level='WARNING'
                )
            # The same person can be in the list twice, for example with a phone and with e-mail
            base = key = str(person or f'recipient {number}')
            count = 1
            while key in self._recipient_by_key:
                count += 1
                key = f'{base} ({count})'
            self._recipient_by_key[key] = r

    def _clock_arg(self, key: str, default: str):
        try:
            return parse_clock(self.args.get(key, default))
        except (TypeError, ValueError):
            self.ADapi.log(
                f"{self.name}: {key} must be a clock time like '{default}'. Using {default}.", level='WARNING'
            )
            return parse_clock(default)

    def _hours(self, value, default: float) -> float:
        """Hours to wait until home. 0 is no limit."""
        if value is None:
            return default
        try:
            hours = float(value)
            if hours >= 0 and math.isfinite(hours):
                return hours
        except (TypeError, ValueError):
            pass
        self._warn_once(('max_wait_hours', str(value)), f"max_wait_hours cannot be {value}. Using {default:g}.")
        return default

    def _setup_waiting(self) -> None:
        """Load the messages that were waiting and listen for what can release them."""
        self._lock = RLock()
        self._requests = deque()  # Filled by the thread of the calling app, emptied in this app's own thread
        self._waiting = []  # Changed only in this app's own thread, and by terminate
        self._dirty = False  # The file is older than the list
        self._wake = None
        self._running = True
        self.max_wait_hours = self._hours(self.args.get('max_wait_hours'), 10.0)
        self.house = HouseClock(
            self.AD.tz,
            self._clock_arg('daytime_start', '09:00:00'),
            self._clock_arg('night_start', '22:00:00'),
        )

        # json_path is a folder, or a file when it ends with .json
        path = self.args.get('json_path') or os.path.join(str(self.AD.config_dir), 'persistent', 'notify_mobiles')
        self.json_file = str(path)
        if not self.json_file.endswith('.json'):
            self.json_file = os.path.join(self.json_file, f'{self.name}.json')
        self._load()

        self.ADapi.listen_event(self._mode_event, translations.MODE_CHANGE, namespace=self.HASS_namespace)
        for tracker in {r['tracker'] for r in self.recipients if r.get('tracker')}:
            self.ADapi.listen_state(self._came_home, tracker, new='home', namespace=self.HASS_namespace)
        if self._waiting:
            self.ADapi.run_in(self._process, 0)

    def _load(self) -> None:
        try:
            content = read_json(self.json_file)
            self.house.load(content.get('house'))
            for stored in content.get('waiting', []):
                record = {key: stored[key] for key in RECORD_KEYS}
                for key in DATETIME_KEYS:
                    record[key] = from_iso(record[key])
                self._waiting.append(record)
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
            self.ADapi.log(f"{self.name}: Could not read all of {self.json_file}: {e!r}", level='WARNING')

    def _save(self) -> None:
        waiting = [
            {key: to_iso(value) if key in DATETIME_KEYS else value for key, value in record.items()}
            for record in self._waiting
        ]
        try:
            write_json(self.json_file, {'version': 1, 'house': self.house.dump(), 'waiting': waiting})
            self._dirty = False
        except (OSError, TypeError, ValueError) as e:
            self._warn_once(
                'json', f"Could not write {self.json_file}: {e}. Waiting messages are lost at a restart. "
                "Set json_path to a folder the app can write to."
            )

    # ------------------------------------------------------------------ #
    # Sending
    # ------------------------------------------------------------------ #

    def send_notification(self, **kwargs) -> None:
        """Send a notification to a subset of configured mobile devices.

        Parameters
        ----------
        message : str
            The text that will appear in the notification. Mandatory.
            ``clear_notification`` clears the notification with the same tag
            on Companion app devices and is not sent to other receivers. It is
            sent at once, home or not, and removes a waiting message with
            the same tag.
        message_title : str, optional
            Title shown in the notification. Defaults to ``Home Assistant``.
        message_recipient : Union[str, Iterable[str], bool], optional
            * ``True``  - all recipients receive the message (default).
            * ``"person_name"`` - only the recipient whose ``person`` key matches.
            * ``["person1", "person2"]`` - a whitelist.
            * An empty list, ``None`` or ``False`` - nobody.
        also_if_not_home : bool, optional
            If ``False`` (default) and a recipient has a ``tracker`` that is not
            currently ``home`` the notification is skipped for that recipient.
            A tracker that is ``unavailable`` or ``unknown`` does not stop it.
        data : dict, optional
            Extra data passed to Companion app receivers. ``clickAction`` is added
            automatically if missing. ``email_level`` (``info``, ``warning`` or
            ``alert``) sets the look of the HTML e-mail and is not passed on.
        deliver : str, optional
            * ``now`` - at once (default).
            * ``morning`` - at once, but not in the night: then when it ends.
            * ``daytime`` - at once from ``daytime_start`` until night,
              otherwise at the next ``daytime_start``.

            E-mail receivers get the message at once in all three.
        critical : bool, optional
            Adds the critical payload for iOS and Android. Never held.
        only_when_away : bool, optional
            Only recipients who are not home. Wins over ``also_if_not_home``
            and ``wait_until_home``.
        wait_until_home : bool, optional
            Hold the message for a recipient who is away until they are home,
            instead of skipping it. No effect with ``also_if_not_home``.
        max_wait_hours : float, optional
            Longest wait until home, counted from when ``deliver`` allows the
            message. ``None`` uses the app's own setting, ``0`` is no limit.
        """
        message = kwargs.get('message')
        if not message:
            self.ADapi.log("send_notification called without a message", level='WARNING')
            return

        recipient_filter = kwargs.get('message_recipient', True)

        # Normalise recipient filter: None means everyone, otherwise a set of names
        recipient_set: Set[str] | None
        if recipient_filter is True:
            recipient_set = None
        elif not recipient_filter:
            return
        elif isinstance(recipient_filter, str):
            recipient_set = {recipient_filter}
        else:
            recipient_set = set(recipient_filter)
        if recipient_set is not None:
            for label in recipient_set - {r.get('person') for r in self.recipients}:
                self._warn_once(('label', label), f"No recipient has the person label '{label}'.")

        deliver = kwargs.get('deliver') or 'now'
        if deliver not in DELIVER:
            self._warn_once(('deliver', str(deliver)), f"deliver cannot be '{deliver}'. Sending at once.")
            deliver = 'now'
        clear = message == 'clear_notification'
        critical = bool(kwargs.get('critical', False))

        # Make sure we do not mutate the caller's dict
        data = dict(kwargs.get('data') or {})
        data.setdefault('clickAction', 'noAction')
        content = {'message': message, 'title': kwargs.get('message_title', 'Home Assistant'), 'data': data}
        presence = {
            'also_if_not_home': bool(kwargs.get('also_if_not_home', False)),
            'only_when_away': bool(kwargs.get('only_when_away', False)),
            'wait_until_home': bool(kwargs.get('wait_until_home', False)),
        }
        max_wait_hours = self._hours(kwargs.get('max_wait_hours'), self.max_wait_hours)
        never_hold = critical or not self._running
        now = self._now()

        send_to = []
        hold = []
        for key, r in self._recipient_by_key.items():
            # Skip recipients that are not in the whitelist
            if recipient_set is not None and r.get('person') not in recipient_set:
                continue
            if clear:
                send_to.append(key)
                continue

            when = 'now' if never_hold or self._is_email(r) else deliver
            time_is_right = self.house.time_is_right(when, now)
            action = self._presence(r, presence) if time_is_right else 'wait'
            if action == 'send' or (action == 'wait' and never_hold):
                send_to.append(key)
            elif action == 'wait':
                hold.append({
                    'recipient': key,
                    **deepcopy(content),
                    'deliver': when,
                    **presence,
                    'max_wait_hours': max_wait_hours,
                    'since': now,
                    'ready_at': now if time_is_right else None,
                })

        # A message with the same tag, also a clear, takes the place of the one that waits
        tag = data.get('tag')
        with self._lock:
            replaces = tag is not None and bool(send_to) and bool(self._waiting or self._requests)
        if hold or replaces:
            self._requests.append({'tag': tag, 'recipients': send_to, 'hold': hold})
            self.ADapi.run_in(self._process, 0)

        for key in send_to:
            self._send(self._recipient_by_key[key], content, critical)

    @staticmethod
    def _is_email(recipient) -> bool:
        return recipient.get('send_via', 'notify') == 'email'

    def _presence(self, recipient, presence) -> str:
        """What the tracker says about this message now: 'send', 'wait' or 'drop'."""
        only_when_away = presence['only_when_away']
        if presence['also_if_not_home'] and not only_when_away:
            return 'send'
        state = 'home'
        if recipient.get('tracker'):
            state = self.ADapi.get_state(recipient['tracker'], namespace=self.HASS_namespace)
        if only_when_away:
            return 'drop' if state == 'home' else 'send'
        if state == 'home':
            return 'send'
        if presence['wait_until_home']:
            return 'wait'
        return 'send' if state in (None, 'unavailable', 'unknown') else 'drop'

    def _send(self, recipient, content, critical=False) -> None:
        """Send to every receiver of one recipient."""
        message = content['message']
        title = content['title']
        data = dict(content['data'])
        email_level = data.pop('email_level', 'info')
        send_via_email = self._is_email(recipient)

        receivers = recipient.get('receiver') or []
        if isinstance(receivers, str):
            receivers = [receivers]

        for receiver in receivers:
            # companion_app is for a group of phones, which can have any name. A notify entity never takes data
            is_companion = str(receiver).startswith('mobile_app_') or (
                bool(recipient.get('companion_app')) and not str(receiver).startswith('notify.')
            )
            if message == 'clear_notification':
                # Only the Companion app understands this message
                if send_via_email or not is_companion:
                    continue
                self.ADapi.call_service(
                    f'notify/{receiver}',
                    namespace=self.HASS_namespace,
                    message=message,
                    data=data,
                )
            elif send_via_email:
                # Receiver is a notify entity from the Home Assistant SMTP integration
                entity_id = receiver if str(receiver).startswith('notify.') else f'notify.{receiver}'
                email_kwargs = {key: data[key] for key in ('html', 'attachments', 'priority') if key in data}
                if self.email_html and 'html' not in email_kwargs:
                    rendered_html = self._render_email(title, message, email_level)
                    if rendered_html:
                        email_kwargs['html'] = rendered_html
                self.ADapi.call_service(
                    'smtp/send_message',
                    namespace=self.HASS_namespace,
                    entity_id=entity_id,
                    message=message,
                    title=title,
                    **email_kwargs,
                )
            elif is_companion:
                self.ADapi.call_service(
                    f'notify/{receiver}',
                    namespace=self.HASS_namespace,
                    message=message,
                    title=title,
                    data=merge_critical(data) if critical else data,
                )
            elif str(receiver).startswith('notify.'):
                # A notify entity takes only message and title
                self.ADapi.call_service(
                    'notify/send_message',
                    namespace=self.HASS_namespace,
                    entity_id=receiver,
                    message=message,
                    title=title,
                )
            else:
                # The data is made for the Companion app, other services can refuse it
                self.ADapi.call_service(
                    f'notify/{receiver}',
                    namespace=self.HASS_namespace,
                    message=message,
                    title=title,
                )

    def _render_email(self, title, message, level) -> str:
        """HTML part for send_via: email. An empty string sends the mail as plain text."""
        try:
            html, _ = render_email(title, message, level=level, footer=self.email_footer, lang=self.email_language)
        except Exception as e:
            self.ADapi.log(f"{self.name}: Could not build the HTML e-mail, sending plain text: {e}", level='WARNING')
            return ''
        return html

    # ------------------------------------------------------------------ #
    # Waiting messages. Runs in this app's own thread, except _now and terminate's use of _take_requests
    # ------------------------------------------------------------------ #

    def _now(self) -> datetime:
        return self.ADapi.get_now().astimezone(timezone.utc)

    def _take_requests(self) -> None:
        """Move what the calling apps have asked for into the list, in the order it was asked."""
        while self._requests:
            request = self._requests.popleft()
            tag = request['tag']
            if tag is not None:
                replaced = set(request['recipients']) | {record['recipient'] for record in request['hold']}
                self._waiting = [
                    record for record in self._waiting
                    if record['recipient'] not in replaced or record['data'].get('tag') != tag
                ]
            self._waiting.extend(request['hold'])
            self._dirty = True

    def _mode_event(self, event_name, data, **kwargs) -> None:
        """Night modes start the night and other house modes end it. While the house is away the clock decides."""
        mode = data.get('mode')
        if not isinstance(mode, str) or '_' in mode:
            return  # <mode>_<room> is for one room
        if mode == translations.away:
            changed = self.house.away_mode()
        elif mode.startswith(translations.night):
            changed = self.house.house_mode(True, self._now())
        elif self._ends_night(mode):
            changed = self.house.house_mode(False, self._now())
        else:
            return
        if changed:
            self._dirty = True
        self._process()

    def _ends_night(self, mode: str) -> bool:
        """Every mode except night modes, off and away, as in Lightwand. The caller has handled night and away."""
        if mode == translations.off:
            return False  # Also used to turn off the lights at bedtime
        if not self.house.away:
            return True
        # These do not mean that someone is home, so the house is still away and the clock decides
        if mode in (translations.automagical, translations.morning, translations.wash, translations.custom):
            return True
        return mode not in (translations.fire, translations.false_alarm, translations.reset) and mode not in self._siri_words

    def _came_home(self, entity, attribute, old, new, **kwargs) -> None:
        self._process()

    def _process(self, **kwargs) -> None:
        """Send what is due, drop what has waited too long and set the timer for the rest."""
        with self._lock:
            if not self._running:
                return
            self._take_requests()
        now = self._now()
        keep = []
        due = {}
        for record in self._waiting:
            result = self._judge(record, now)
            if result == 'keep':
                keep.append(record)
            else:
                self._dirty = True
                if result == 'send':
                    due.setdefault(record['recipient'], []).append(record)

        with self._lock:
            if not self._running:
                return  # terminate has stored the messages, the next start sends them
            self._waiting = keep
            if self._dirty:
                self._save()
        self._set_timer(now)

        for key, records in due.items():
            content = records[0] if len(records) == 1 else self._summary(records)
            try:
                self._send(self._recipient_by_key[key], content)
            except Exception as e:
                self.ADapi.log(f"{self.name}: Could not send '{content['title']}' to {key}: {e!r}", level='ERROR')

    def _judge(self, record, now) -> str:
        """What to do with a waiting message now: 'send', 'keep' or 'drop'."""
        recipient = self._recipient_by_key.get(record['recipient'])
        if recipient is None:
            self.ADapi.log(
                f"{self.name}: '{record['title']}' is not sent, {record['recipient']} is no longer a recipient."
            )
            return 'drop'

        time_is_right = self.house.time_is_right(record['deliver'], now)
        if time_is_right and record['ready_at'] is None:
            # The time can have come while the app was stopped
            record['ready_at'] = min(now, self.house.next_daytime(record['since']))
            self._dirty = True
        expires = self._expires(record)
        if expires is not None and expires <= now:
            self.ADapi.log(
                f"{self.name}: '{record['title']}' is not sent, {record['recipient']} was not home "
                f"within {record['max_wait_hours']:g} hours."
            )
            return 'drop'

        action = self._presence(recipient, record)
        if time_is_right:
            return 'keep' if action == 'wait' else action
        if action == 'send' and record['ready_at'] is not None:
            # Came home in the night: now it waits for the time again, and that wait has no limit
            record['since'] = now
            record['ready_at'] = None
            self._dirty = True
        return 'keep'

    @staticmethod
    def _expires(record) -> datetime | None:
        """When a message is dropped. Only the wait until home has a limit."""
        waits = record['wait_until_home'] and not record['also_if_not_home'] and not record['only_when_away']
        if not waits or record['ready_at'] is None or not record['max_wait_hours']:
            return None
        return record['ready_at'] + timedelta(hours=record['max_wait_hours'])

    @staticmethod
    def _summary(records) -> dict:
        """One notification for several messages, so the phone makes one sound."""
        lines = [' '.join(f"{record['title']}: {record['message']}".split()) for record in records]
        return {
            'message': '\n'.join(lines),
            'title': f'{len(records)} messages',
            'data': {'tag': f"notify_mobiles_{records[0]['deliver']}", 'clickAction': 'noAction'},
        }

    def _set_timer(self, now) -> None:
        """One timer for the next moment the clock can change something."""
        if self._wake is not None and self.ADapi.timer_running(self._wake):
            self.ADapi.cancel_timer(self._wake, silent=True)
        self._wake = None
        moments = [self._expires(record) for record in self._waiting]
        if any(not self.house.time_is_right(record['deliver'], now) for record in self._waiting):
            moments.append(self.house.next_daytime(now))
        moments = [moment for moment in moments if moment is not None]
        if moments:
            seconds = math.ceil((min(moments) - now).total_seconds())
            self._wake = self.ADapi.run_in(self._process, max(1, seconds))

    # ------------------------------------------------------------------ #
    # iOS events and state changes
    # ------------------------------------------------------------------ #

    def ios_event(self, event_name, data, **kwargs) -> None:
        """Listen for iOS events configured with ``siri_message``."""
        message_from_ios = data.get("message")
        if message_from_ios is None:
            return

        for message in self.siri_messages:
            if message_from_ios == message.get('message') and 'notify_receiver' in message:
                self.send_notification(
                    message=message.get('notify_message', message_from_ios),
                    message_title=message.get('notify_title', 'Home Assistant'),
                    message_recipient=message['notify_receiver'],
                    **{key: message[key] for key in DELIVERY_KEYS if key in message},
                )
        self.ADapi.fire_event(translations.MODE_CHANGE, mode=message_from_ios, namespace=self.HASS_namespace)

    def stateChanged(self, entity, attribute, old, new, kwargs) -> None:
        """Listen for state changes and forward a notification."""
        message = kwargs['message']
        if 'notify_receiver' in message:
            self.send_notification(
                message=f"{message.get('notify_message', entity)} {new}",
                message_title=message.get('notify_title', 'Home Assistant'),
                message_recipient=message['notify_receiver'],
                **{key: message[key] for key in DELIVERY_KEYS if key in message},
            )
