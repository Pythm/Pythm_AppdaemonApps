""" Ask an AI agent from Home Assistant

    Press a button to send the text in an input_text to the agent. The answer replaces the text.
    Uses ad-AgentGateway: https://github.com/Pythm/ad-AgentGateway

    @Pythm / https://github.com/Pythm
"""

__version__ = "0.1.0"

from appdaemon import adbase as ad

NO_VALUE = (None, '', 'unavailable', 'unknown')
# Longest state Home Assistant can hold
TEXT_MAX = 255
# A push message has limited room, a longer one may not arrive
NOTIFY_MAX = 2000
# Seconds after the timeout before the app stops waiting for the gateway, which drops questions when it reloads
SAFETY_MARGIN = 30


class AskAgent(ad.ADBase):
    """ One or more pairs of a button and a text field. """

    def initialize(self) -> None:
        self.ADapi = self.get_ad_api()
        self.HASS_namespace = self.args.get('HASS_namespace', 'default')
        self.agent_gateway = self.args['agent_gateway']
        self.timeout_seconds = float(self.args.get('timeout_seconds', 300))
        self.notify_app = self.args.get('notify_app', 'notify_mobiles')
        self.notify_receiver = self.args.get('notify_receiver')
        self.notify_title = self.args.get('notify_title', 'Answer from the agent')

        self._waiting = {}  # Text field -> safety timer, while the agent has the question
        self._answers = {}  # Text field -> the last answer written there

        for question in self.args['questions']:
            button, text = question['button'], question['text']
            for entity in (button, text):
                if not self.ADapi.entity_exists(entity, namespace=self.HASS_namespace):
                    self.ADapi.log(f"{self.name}: {entity} does not exist.", level='WARNING')
            self.ADapi.listen_state(self.pressed, button, namespace=self.HASS_namespace, text=text)

    def pressed(self, entity, attribute, old, new, **kwargs) -> None:
        """ Send the text to the agent. """
        # A button that comes back after a restart is not pressed. One that has never been pressed is 'unknown'
        if old in (None, 'unavailable') or new in NO_VALUE or new == 'off':
            return
        field = kwargs['text']
        if field in self._waiting:
            return
        text = self.ADapi.get_state(field, namespace=self.HASS_namespace)
        if text in NO_VALUE or not text.strip() or text == self._answers.get(field):
            return

        def callback(answer, extra):
            # Runs in the thread of the gateway
            self.ADapi.run_in(self.answered, 0, field=field, timer=timer, answer=answer)

        timer = self.ADapi.run_in(self.gave_up, self.timeout_seconds + SAFETY_MARGIN, field=field)
        self._waiting[field] = timer
        try:
            gateway = self.ADapi.get_app(self.agent_gateway)
            gateway.ask(
                source=self.name,
                text=text,
                callback=callback,
                max_length=self._room(field),
                timeout_seconds=self.timeout_seconds,
            )
        except Exception as e:
            self._stop_waiting(field)
            self.ADapi.log(
                f"{self.name}: Could not ask '{self.agent_gateway}': {e!r}. Check that the app is running and that "
                "ad-AgentGateway is up to date.",
                level='WARNING'
            )

    def answered(self, **kwargs) -> None:
        """ Write the answer in the text field. Without one the question stays. """
        field = kwargs['field']
        if self._waiting.get(field) != kwargs['timer']:
            return  # Too late
        self._stop_waiting(field)
        answer = kwargs['answer']
        if answer is None:
            return  # The gateway has logged why

        room = self._room(field)
        value = ' '.join(answer.split())
        cut = len(value) > room
        if cut:
            value = value[:room - 1].rstrip() + '…'
        self._answers[field] = value
        self.ADapi.call_service(
            f"{field.split('.')[0]}/set_value", namespace=self.HASS_namespace, entity_id=field, value=value
        )
        if cut:
            self._notify(field, answer)

    def gave_up(self, **kwargs) -> None:
        """ The gateway never called back. """
        field = kwargs['field']
        self._waiting.pop(field, None)
        self.ADapi.log(f"{self.name}: No reply from '{self.agent_gateway}' to the question in {field}.", level='WARNING')

    def _stop_waiting(self, field) -> None:
        self.ADapi.cancel_timer(self._waiting.pop(field), silent=True)

    def _room(self, field) -> int:
        """ The number of characters the text field can hold. """
        try:
            return min(int(self.ADapi.get_state(field, attribute='max', namespace=self.HASS_namespace)), TEXT_MAX)
        except (TypeError, ValueError):
            return TEXT_MAX

    def _notify(self, field, answer) -> None:
        """ The whole answer, when the text field was too short. Also to people who are away: they just asked. """
        if not self.notify_receiver:
            return
        notify_app = self.ADapi.get_app(self.notify_app)
        if notify_app is None:
            self.ADapi.log(f"{self.name}: Could not find app '{self.notify_app}'.", level='ERROR')
            return
        if len(answer) > NOTIFY_MAX:
            answer = answer[:NOTIFY_MAX - 1] + '…'
        notify_app.send_notification(
            message=answer,
            message_title=self.notify_title,
            message_recipient=self.notify_receiver,
            also_if_not_home=True,
            data={'tag': f'{self.name}_{field}'},
        )
