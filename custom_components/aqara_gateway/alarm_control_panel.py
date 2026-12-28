"""Aqara Gateway Alarm Control Panel."""

import asyncio
import logging
from datetime import timedelta

from homeassistant.components.alarm_control_panel import (
    AlarmControlPanelEntity,
    AlarmControlPanelEntityFeature,
    AlarmControlPanelState,
)
from homeassistant.const import CONF_PASSWORD

from . import DOMAIN, GatewayGenericDevice
from .core.gateway import Gateway
from .core.shell import (
    TelnetShell,
    TelnetShellE1,
    TelnetShellG2H,
    TelnetShellG3,
    TelnetShellM2POE,
)
from .core.utils import Utils

_LOGGER = logging.getLogger(__name__)

SCAN_INTERVAL = timedelta(seconds=30)

ALARM_STATES = [
    AlarmControlPanelState.ARMED_HOME,
    AlarmControlPanelState.ARMED_AWAY,
    AlarmControlPanelState.ARMED_NIGHT,
    AlarmControlPanelState.DISARMED,
]


async def async_setup_entry(hass, config_entry, async_add_entities):
    """Set up the Aqara Gateway Alarm Control Panel platform."""

    def setup(gateway: Gateway, device: dict, attr: str):
        if Utils.gateway_alarm_mode_supported(device['model']):
            async_add_entities([AqaraGatewayAlarm(gateway, device, attr)], True)

    gateway: Gateway = hass.data[DOMAIN][config_entry.entry_id]
    gateway.add_setup('alarm_control_panel', setup)


async def async_unload_entry(hass, entry):
    # pylint: disable=unused-argument
    """Unload entry."""
    return True


class AqaraGatewayAlarm(GatewayGenericDevice, AlarmControlPanelEntity):
    """Representation of an Aqara Gateway Alarm Control Panel."""

    _attr_alarm_state: AlarmControlPanelState | None = None
    _attr_code_arm_required = False
    _attr_supported_features = (
        AlarmControlPanelEntityFeature.ARM_HOME
        | AlarmControlPanelEntityFeature.ARM_AWAY
        | AlarmControlPanelEntityFeature.ARM_NIGHT
    )

    def __init__(self, gateway: Gateway, device: dict, attr: str):
        """Initialize the Alarm Panel without blocking I/O."""
        self._device_name = Utils.get_device_name(device['model']).lower()
        self._password = (
            gateway.options.get(CONF_PASSWORD, '')
            if hasattr(gateway, 'options') and isinstance(gateway.options, dict)
            else ''
        )
        self._available = True
        self._lock = asyncio.Lock()
        device['domain'] = 'alarm_control_panel'
        super().__init__(gateway, device, attr)
        self.entity_id = f'alarm_control_panel.{self._unique_id}'

    def _create_shell(self) -> TelnetShell:
        """Create a Telnet shell matching the gateway model."""
        name = self._device_name
        if 'e1' in name:
            return TelnetShellE1(self.gateway.host, self._password)
        if any(k in name for k in ('g2h pro', 'g3', 'g5 pro', 'm100', 'm200', 'g410')):
            return TelnetShellG3(self.gateway.host, self._password)
        if 'g2h' in name:
            return TelnetShellG2H(self.gateway.host, self._password)
        if any(k in name for k in ('m2 2022', 'm1s 2022', 'm3', 'm1s gen2', 'v1')):
            return TelnetShellM2POE(self.gateway.host, self._password)
        return TelnetShell(self.gateway.host, self._password)

    @property
    def should_poll(self) -> bool:
        """Poll gateway arming properties periodically."""
        return True

    @property
    def available(self) -> bool:
        """Return availability."""
        return self._available and super().available

    @property
    def icon(self) -> str:
        """Return icon."""
        return 'mdi:shield-home'

    @property
    def supported_features(self):
        """Flag supported features."""
        return self._attr_supported_features

    @property
    def code_arm_required(self) -> bool:
        """Return code arm required."""
        return False

    async def async_added_to_hass(self):
        """Do not subscribe to generic MQTT callbacks on lumi.0."""

    async def async_will_remove_from_hass(self) -> None:
        """Nothing to unsubscribe on removal."""

    def _read_state_sync(self) -> AlarmControlPanelState:
        """Read current alarm state from gateway over a short-lived Telnet session."""
        shell = self._create_shell()
        try:
            shell.login()
            alarm_triggered = shell.get_prop('persist.app.arming_alarm')
            if alarm_triggered == 'true':
                return AlarmControlPanelState.TRIGGERED

            guard = shell.get_prop('persist.app.arming_guard')
            if guard != 'true':
                return AlarmControlPanelState.DISARMED

            raw = shell.get_prop('persist.app.arming_state')
            if raw not in ('0', '1', '2', '3'):
                raw = shell.get_prop('persist.app.arming_state')
            if raw in ('0', '1', '2', '3'):
                return ALARM_STATES[int(raw)]
            return AlarmControlPanelState.DISARMED
        finally:
            try:
                shell.close()
            except Exception:
                pass

    def _write_state_sync(self, state: int) -> AlarmControlPanelState:
        """Apply arm/disarm state on gateway over a short-lived Telnet session."""
        shell = self._create_shell()
        try:
            shell.login()
            if state in (0, 1, 2):
                shell.set_prop('persist.app.arming_state', str(state))
                shell.set_prop('persist.app.arming_guard', 'true')
                shell.run_basis_cli('-arm -g')
            else:
                shell.set_prop('persist.app.arming_guard', 'false')
                shell.run_basis_cli('-arm -u')
            return ALARM_STATES[state]
        finally:
            try:
                shell.close()
            except Exception:
                pass

    async def async_update(self) -> None:
        """Poll current alarm state without blocking the event loop."""
        async with self._lock:
            try:
                self._attr_alarm_state = await self.hass.async_add_executor_job(
                    self._read_state_sync
                )
                self._available = True
            except Exception as err:
                _LOGGER.debug(
                    'Failed to poll Aqara gateway alarm state (%s): %s',
                    self.gateway.host,
                    err,
                )
                self._available = False

    async def _async_set_state(self, state: int) -> None:
        """Set alarm state via executor and write HA state."""
        async with self._lock:
            self._attr_alarm_state = await self.hass.async_add_executor_job(
                self._write_state_sync, state
            )
            self._available = True
            self.async_write_ha_state()

    async def async_alarm_disarm(self, code=None) -> None:
        """Send disarm command."""
        await self._async_set_state(3)

    async def async_alarm_arm_home(self, code=None) -> None:
        """Send arm home command."""
        await self._async_set_state(0)

    async def async_alarm_arm_away(self, code=None) -> None:
        """Send arm away command."""
        await self._async_set_state(1)

    async def async_alarm_arm_night(self, code=None) -> None:
        """Send arm night command."""
        await self._async_set_state(2)
