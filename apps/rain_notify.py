""" Notify when it starts to rain or if it is windy and windows are open

    @Pythm / https://github.com/Pythm
"""

__version__ = "0.3.0"

from appdaemon import adbase as ad

from utils_apps import delivery_options

# What a notification can be about, in the order it is checked. Also the keys in the weather event
REASONS = ('rain', 'wind', 'lux')

# Seconds between two notifications when the first one has been cleared
CLEARED_INTERVAL = 3600

class Rain_Notify(ad.ADBase):

    def initialize(self):

        self.ADapi = self.get_ad_api()
        name_of_notify_app = self.args.get('notify_app', 'notify_mobiles')
        self.notify_app = self.ADapi.get_app(name_of_notify_app)
        if self.notify_app is None:
            self.ADapi.log(f"{self.name}: Could not find app '{name_of_notify_app}'. Add it to 'dependencies'. Aborting setup", level = 'ERROR')
            return
        self.notify_receiver = self.args['notify_receiver']
        self.delivery:dict = delivery_options(self.args, wait_until_home = True, max_wait_hours = 24)

            # Namespaces
        self.HASS_namespace = self.args.get('HASS_namespace', 'default')

        windowsensors = self.args['windowsensors']
        if isinstance(windowsensors, str):
            windowsensors = [windowsensors]
        self.windowsensors:list = list(windowsensors)

        # Only one notification of any kind is sent every notify_interval seconds.
        # When it has been cleared a new one can come after CLEARED_INTERVAL.
        self.sent_at:float = 0
        self.next_notice:float = 0
        self.notify_interval:int = int(self.args.get('notify_interval', 10800))

        self.rain_amount:float = float(self.args.get('rain_amount', 0.1))

        self.anemometer_speed:float = float(self.args.get('anemometer_speed',40))

        self.lux_level = self.args.get('lux_level', None)
        if self.lux_level is not None:
            self.lux_level = float(self.lux_level)

        # {windows} is replaced with the names of the sensors that are on
        self.texts = {
            'rain' : (self.args.get('rain_title', 'Rain'), self.args.get('rain_message', "It's raining and {windows} is open")),
            'wind' : (self.args.get('wind_title', 'Wind'), self.args.get('wind_message', "It's windy and {windows} is open")),
            'lux' : (self.args.get('lux_title', 'Lux'), self.args.get('lux_message', "It's getting dark and {windows} needs attention")),
        }

        # What the notification that can be out now is about. One from before a restart is not known,
        # so at start it can be any of them.
        self.notified:set = set(REASONS)

        self.ADapi.listen_event(self.weather_event, 'WEATHER_CHANGE',
            namespace = self.HASS_namespace
        )
        for window in self.windowsensors:
            self.ADapi.listen_state(self._window_closed, window,
                new = 'off',
                namespace = self.HASS_namespace
            )

    def _number(self, value) -> float | None:
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    def weather_event(self, event_name, data, **kwargs) -> None:
        """ Listens for weather change from the weather app """

        values = {reason : self._number(data.get(reason)) for reason in REASONS}
        reason = self._reason(values)
        if reason is None:
            # A value that is missing does not tell that the weather is over
            if any(values[notified] is not None for notified in self.notified):
                self._clear_notification()
            return
        now = self.ADapi.get_now().timestamp()
        if now < self.next_notice:
            return

        windows = self.windowsopened()
        if not windows:
            return

        title, message = self.texts[reason]
        self.notify_app.send_notification(
            message = message.replace('{windows}', ', '.join(windows)),
            message_title = title,
            message_recipient = self.notify_receiver,
            data = {'tag' : str(self.name)},
            **self.delivery
        )
        self.notified = {reason}
        self.sent_at = now
        self.next_notice = now + self.notify_interval

    def _reason(self, values:dict) -> str | None:
        """ What the weather gives reason to notify about """

        if values['rain'] is not None and values['rain'] >= self.rain_amount:
            return 'rain'
        if values['wind'] is not None and values['wind'] >= self.anemometer_speed:
            return 'wind'
        if self.lux_level is not None and values['lux'] is not None and values['lux'] < self.lux_level:
            return 'lux'
        return None

    def _window_closed(self, entity, attribute, old, new, **kwargs) -> None:
        if not self.windowsopened():
            self._clear_notification()

    def _clear_notification(self) -> None:
        """ Removes the notification from the phones, also one that waits for someone to come home """

        if not self.notified:
            return
        self.notified = set()
        self.next_notice = min(self.next_notice, self.sent_at + CLEARED_INTERVAL)
        self.notify_app.send_notification(
            message = "clear_notification",
            message_recipient = self.notify_receiver,
            also_if_not_home = True,
            data = {'tag' : str(self.name)}
        )

    def windowsopened(self) -> list:
        """ Returns the names of the sensors that are on (open) """

        opened = []
        for window in self.windowsensors:
            if self.ADapi.get_state(window, namespace = self.HASS_namespace) == 'on':
                name = self.ADapi.get_state(window, attribute = 'friendly_name', namespace = self.HASS_namespace)
                opened.append(str(name or window).strip())
        return opened
