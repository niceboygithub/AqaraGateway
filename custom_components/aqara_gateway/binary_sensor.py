"""Support for Xiaomi Aqara binary sensors."""
import time

from homeassistant.components.automation import ATTR_LAST_TRIGGERED
from homeassistant.components.binary_sensor import (
    BinarySensorEntity,
    BinarySensorDeviceClass,
)
try:
    from homeassistant.core_config import DATA_CUSTOMIZE
except:
    from homeassistant.config import DATA_CUSTOMIZE
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.util.dt import now
from homeassistant.const import (
    ATTR_BATTERY_LEVEL,
    ATTR_VOLTAGE,
    STATE_OFF,
    STATE_ON,
)

from . import DOMAIN, GatewayGenericDevice
from .core.gateway import Gateway
from .core.const import (
    ATTR_ANGLE,
    ATTR_CHIP_TEMPERATURE,
    ATTR_ELAPSED_TIME,
    ATTR_FW_VER,
    ATTR_DENSITY,
    ATTR_LQI,
    ATTR_OPEN_SINCE,
    BATTERY,
    BUTTON,
    BUTTON_BOTH,
    CHIP_TEMPERATURE,
    CONF_INVERT_STATE,
    CONF_OCCUPANCY_TIMEOUT,
    CUBE,
    ELAPSED_TIME,
    FW_VER,
    GAS_DENSITY,
    NO_CLOSE,
    LQI,
    VOLTAGE,
    VIBRATION,
    SMOKE_DENSITY,
    )


DEVICE_CLASS = {
    'contact': BinarySensorDeviceClass.DOOR,
    'water_leak': BinarySensorDeviceClass.MOISTURE,
}


async def async_setup_entry(hass, config_entry, async_add_entities):
    """ Perform the setup for Xiaomi/Aqara devices. """
    # Before 0.3.7, spaces were replaced only in entity_id, not unique_id.
    # Prefer the original registration if both exist, but keep a replacement
    # that the user has already renamed after removing the original.
    lock_attrs = ('auto locking', 'lock by handle', 'away mode')
    registered_ids = {
        entry.unique_id
        for entry in er.async_entries_for_config_entry(
            er.async_get(hass), config_entry.entry_id
        )
        if entry.platform == DOMAIN and entry.entity_id.startswith('binary_sensor.')
    }

    def setup(gateway: Gateway, device: dict, attr: str):
        if attr == 'action':
            async_add_entities([GatewayAction(gateway, device, attr)])
        elif attr == 'switch':
            async_add_entities([GatewayButtonSwitch(gateway, device, attr)])
        elif attr == 'contact':
            async_add_entities([GatewayDoorSensor(gateway, device, attr)])
        elif attr == 'gas':
            async_add_entities([GatewayNatgasSensor(gateway, device, attr)])
        elif attr == 'smoke':
            async_add_entities([GatewaySmokeSensor(gateway, device, attr)])
        elif attr == 'motion':
            async_add_entities([GatewayMotionSensor(gateway, device, attr)])
        elif attr == 'moisture':
            async_add_entities([GatewaWaterLeakSensor(gateway, device, attr)])
        elif attr == 'door_state':  # door state
            async_add_entities([GatewayLockDoorState(gateway, device, attr)])
        elif attr in lock_attrs:
            cls = GatewayBinarySensor if attr == 'away mode' else GatewayLockLockState
            entity = cls(gateway, device, attr)
            legacy_id = f"{device['mac']}_{attr}"
            if legacy_id in registered_ids:
                entity._unique_id = legacy_id
            async_add_entities([entity])
        elif attr == 'latch_state':  # latch state
            async_add_entities([GatewayLockLatchState(gateway, device, attr)])
        else:
            async_add_entities([GatewayBinarySensor(gateway, device, attr)])

    aqara_gateway: Gateway = hass.data[DOMAIN][config_entry.entry_id]
    aqara_gateway.add_setup('binary_sensor', setup)


_RESTORABLE_BINARY_ATTRS = frozenset({
    'moisture',
    'water_leak',
    'contact',
    'smoke',
    'gas',
    'door_state',
    'latch_state',
})


class GatewayBinarySensor(GatewayGenericDevice, BinarySensorEntity, RestoreEntity):
    """Representation of a Xiaomi/Aqara Binary Sensor."""
    _state = False
    _battery = None
    _chip_temperature = None
    _fw_ver = None
    _lqi = None
    _voltage = None
    _should_poll = False
    is_metric = False

    def __init__(self, gateway, device, atrr):
        """Initialize the GatewayButton."""
        device["domain"] = "binary_sensor"
        super().__init__(gateway, device, atrr)

    async def async_added_to_hass(self):
        """Restore last state for persistent binary sensors across HA restarts."""
        if self._attr in _RESTORABLE_BINARY_ATTRS:
            await RestoreEntity.async_added_to_hass(self)
            if (
                self._state is None
                and (last_state := await self.async_get_last_state()) is not None
                and last_state.state in (STATE_ON, STATE_OFF)
            ):
                self._state = last_state.state == STATE_ON
                if last_state.attributes:
                    self._battery = last_state.attributes.get(ATTR_BATTERY_LEVEL, self._battery)
                    self._chip_temperature = last_state.attributes.get(
                        ATTR_CHIP_TEMPERATURE, self._chip_temperature
                    )
                    self._lqi = last_state.attributes.get(ATTR_LQI, self._lqi)
                    self._voltage = last_state.attributes.get(ATTR_VOLTAGE, self._voltage)
        await super().async_added_to_hass()

    async def async_will_remove_from_hass(self) -> None:
        """Unregister from RestoreEntity and gateway updates."""
        if self._attr in _RESTORABLE_BINARY_ATTRS:
            await RestoreEntity.async_will_remove_from_hass(self)
        await super().async_will_remove_from_hass()

    @property
    def should_poll(self):
        """Return True if entity has to be polled for state."""
        return self._should_poll

    @property
    def is_on(self):
        """Return true if sensor is on."""
        return self._state

    @property
    def device_class(self):
        """Return the class of binary sensor."""
        return DEVICE_CLASS.get(self._attr, self._attr)

    def update(self, data: dict = None):
        """Update the sensor state."""
        if self._attr in data:
            custom = self.hass.data[DATA_CUSTOMIZE].get(self.entity_id)
            if not custom.get(CONF_INVERT_STATE):
                # gas and smoke => 1 and 2
                self._state = bool(data[self._attr])
            else:
                self._state = not data[self._attr]

        self.schedule_update_ha_state()

    def reset_state(self):
        self._state = ''
        self.async_write_ha_state()


class GatewayNatgasSensor(GatewayBinarySensor, BinarySensorEntity):
    """Representation of a Xiaomi/Aqara Natgas Sensor."""

    def __init__(
        self,
        gateway,
        device,
        attr,
    ):
        """Initialize the Xiaomi/Aqara Natgas Sensor."""
        self._state = False
        self._chip_temperature = None
        self._density = None
        self._fw_ver = None
        self._lqi = None
        super().__init__(gateway, device, attr)

    @property
    def extra_state_attributes(self):
        """Return the state attributes."""
        attrs = {
            ATTR_CHIP_TEMPERATURE: self._chip_temperature,
            ATTR_DENSITY: self._density,
            ATTR_FW_VER: self._fw_ver,
            ATTR_LQI: self._lqi,
        }
        return attrs

    def update(self, data: dict = None):
        """ update Natgas sensor """

        for key, value in data.items():
            if key == GAS_DENSITY:
                self._density = int(value)
            if key == CHIP_TEMPERATURE:
                self._chip_temperature = value
            if key == FW_VER:
                self._fw_ver = value
            if key == LQI:
                self._lqi = value
            if key == self._attr:
                custom = self.hass.data[DATA_CUSTOMIZE].get(self.entity_id)
                if not custom.get(CONF_INVERT_STATE):
                    self._state = bool(value)
                else:
                    self._state = not value

        self.schedule_update_ha_state()


class GatewayMotionSensor(GatewayBinarySensor):
    """Representation of a Xiaomi/Aqara Motion Sensor."""

    def __init__(
        self,
        gateway,
        device,
        attr,
    ):
        """Initialize the Xiaomi/Aqara Motion Sensor."""
        self._default_delay = None
        self._last_on = 0
        self._last_off = 0
        self._timeout_pos = 0
        self._unsub_set_no_motion = None
        self._state = False
        self._battery = None
        self._chip_temperature = None
        self._lqi = None
        self._voltage = None
        self._open_since = None
        self.is_metric = False
        #if device['model'] in ('lumi.motion.agl02', 'lumi.sensor_motion.aq2', 'lumi.motion.agl04'):
        #    self.is_metric = False
        super().__init__(gateway, device, attr)

    async def async_added_to_hass(self):
        """ add to hass """
        # old version
        self._default_delay = self.device.get(CONF_OCCUPANCY_TIMEOUT, 90)

        custom: dict = self.hass.data[DATA_CUSTOMIZE].get(self.entity_id)
        custom.setdefault(CONF_OCCUPANCY_TIMEOUT, self._default_delay)

        await super().async_added_to_hass()

    @property
    def extra_state_attributes(self):
        """Return the state attributes."""
        self._attrs[ATTR_BATTERY_LEVEL] = self._battery
        self._attrs[ATTR_CHIP_TEMPERATURE] = self._chip_temperature
        self._attrs[ATTR_LQI] = self._lqi
        self._attrs[ATTR_VOLTAGE] = self._voltage
        return self._attrs

    async def _start_no_motion_timer(self, delay: float):
        if self._unsub_set_no_motion:
            self._unsub_set_no_motion()

        self._unsub_set_no_motion = async_call_later(
            self.hass, abs(delay), self._set_no_motion)

    async def _set_no_motion(self, *args):
        self._last_off = time.time()
        self._timeout_pos = 0
        self._unsub_set_no_motion = None
        self._state = False
        self.schedule_update_ha_state()

        # repeat event from Aqara integration
        self.hass.bus.fire('xiaomi_aqara.motion', {
            'entity_id': self.entity_id
        })

    def update(self, data: dict = None):
        """ update motion sensor """

        # https://github.com/AlexxIT/XiaomiGateway3/issues/135
        if 'illuminance' in data and ('lumi.sensor_motion.aq2' in
                                      self.device['device_model']):
            data[self._attr] = 1

        for key, value in data.items():
            if key == BATTERY:
                self._battery = value
            if key == CHIP_TEMPERATURE:
                if self.is_metric:
                    self._chip_temperature = format(
                        (int(value) - 32) * 5 / 9, '.2f') if isinstance(
                        value, (int, float)) else None
                else:
                    self._chip_temperature = value
            if key == NO_CLOSE:  # handle push from the hub
                self._open_since = value
            if key == LQI:
                self._lqi = value
            if key == VOLTAGE:
                self._voltage = format(
                    float(value) / 1000, '.3f') if isinstance(
                    value, (int, float)) else None
            if key == ELAPSED_TIME:
                self._attrs[ATTR_ELAPSED_TIME] = data[ELAPSED_TIME]

        # check only motion=1
        if data.get(self._attr) != 1:
            # handle available change
            self.schedule_update_ha_state()
            return

        # fix 1.4.7_0115 heartbeat error (has motion in heartbeat)
        if 'battery' in data:
            # handle available change
            self.schedule_update_ha_state()
            return

        # check only motion=1
        assert data[self._attr] == 1, data

        # don't trigger motion right after illumination
        time_now = time.time()
        if time_now - self._last_on < 1:
            return

        self._state = True
        self._attrs[ATTR_LAST_TRIGGERED] = now().isoformat(timespec='seconds')
        self._last_on = time_now

        # handle available change
        self.schedule_update_ha_state()

        if self._unsub_set_no_motion:
            self._unsub_set_no_motion()

        custom = self.hass.data[DATA_CUSTOMIZE].get(self.entity_id)
        # if customize of any entity will be changed from GUI - default value
        # for all motion sensors will be erased
        timeout = custom.get(CONF_OCCUPANCY_TIMEOUT, self._default_delay)
        if timeout:
            if isinstance(timeout, list):
                pos = min(self._timeout_pos, len(timeout) - 1)
                delay = timeout[pos]
                self._timeout_pos += 1
            else:
                delay = timeout

            if delay < 0 and time_now + delay < self._last_off:
                delay *= 2

            self.hass.add_job(self._start_no_motion_timer, delay)

        # repeat event from Aqara integration
        self.hass.bus.fire('xiaomi_aqara.motion', {
            'entity_id': self.entity_id
        })


class GatewayDoorSensor(GatewayBinarySensor, BinarySensorEntity):
    # pylint: disable=too-many-instance-attributes
    """Representation of a Xiaomi/Aqara Door Sensor."""

    def __init__(
        self,
        gateway,
        device,
        attr,
    ):
        """Initialize the Xiaomi/Aqara Door Sensor."""
        self._state = False
        self._battery = None
        self._chip_temperature = None
        self._lqi = None
        self._voltage = None
        self._open_since = None
        self.is_metric = True
        self.has_since = False
        if device['model'] in (
                'lumi.sensor_magnet.aq2', 'lumi.magnet.agl02', 'lumi.magnet.ac01'):
            self.is_metric = False
            self.has_since = True
        super().__init__(gateway, device, attr)

    @property
    def extra_state_attributes(self):
        """Return the state attributes."""
        attrs = {
            ATTR_BATTERY_LEVEL: self._battery,
            ATTR_LQI: self._lqi,
            ATTR_VOLTAGE: self._voltage,
            ATTR_CHIP_TEMPERATURE: self._chip_temperature,
        }
        if self.has_since:
            attrs[ATTR_OPEN_SINCE] = self._open_since
        return attrs

    def update(self, data: dict = None):
        """ update door sensor """

        for key, value in data.items():
            if key == BATTERY:
                self._battery = value
            if key == CHIP_TEMPERATURE:
                if self.is_metric:
                    self._chip_temperature = format(
                        (int(value) - 32) * 5 / 9, '.2f') if isinstance(
                        value, (int, float)) else None
                else:
                    self._chip_temperature = value
            if key == NO_CLOSE:  # handle push from the hub
                self._open_since = value
            if key == LQI:
                self._lqi = value
            if key == VOLTAGE:
                self._voltage = format(
                    float(value) / 1000, '.3f') if isinstance(
                    value, (int, float)) else None
            if key == self._attr:
                if (self.device['model'] == 'lumi.magnet.acn001' and
                        self.gateway.cloud == "miot"):
                    value = not value
                custom = self.hass.data[DATA_CUSTOMIZE].get(self.entity_id)
                if not custom.get(CONF_INVERT_STATE):
                    self._state = bool(value)
                else:
                    self._state = not value

        self.schedule_update_ha_state()


class GatewaWaterLeakSensor(GatewayBinarySensor, BinarySensorEntity):
    """Representation of a Xiaomi/Aqara Water Leak Sensor."""

    def __init__(
        self,
        gateway,
        device,
        attr,
    ):
        """Initialize the Xiaomi/Aqara Water Leak Sensor."""
        self._state = False
        self._battery = None
        self._chip_temperature = None
        self._lqi = None
        self._voltage = None
        self._should_poll = False
        self._open_since = None
        self.is_metric = False
        super().__init__(gateway, device, attr)

    @property
    def extra_state_attributes(self):
        """Return the state attributes."""
        attrs = {
            ATTR_BATTERY_LEVEL: self._battery,
            ATTR_CHIP_TEMPERATURE: self._chip_temperature,
            ATTR_LQI: self._lqi,
            ATTR_VOLTAGE: self._voltage,
        }
        return attrs

    def update(self, data: dict = None):
        """ update water leak sensor """
        self._should_poll = False

        for key, value in data.items():
            if key == BATTERY:
                self._battery = value
            if key == CHIP_TEMPERATURE:
                if self.is_metric:
                    self._chip_temperature = format(
                        (int(value) - 32) * 5 / 9, '.2f') if isinstance(
                        value, (int, float)) else None
                else:
                    self._chip_temperature = value
            if key == LQI:
                self._lqi = value
            if key == VOLTAGE:
                self._voltage = format(
                    float(value) / 1000, '.3f') if isinstance(
                    value, (int, float)) else None
            if key == self._attr:
                # if self.device['model'] == 'lumi.flood.agl02':
                #     value = not value
                custom = self.hass.data[DATA_CUSTOMIZE].get(self.entity_id)
                if not custom.get(CONF_INVERT_STATE):
                    self._state = bool(value)
                else:
                    self._state = not value

        self.schedule_update_ha_state()


class GatewaySmokeSensor(GatewayBinarySensor, BinarySensorEntity):
    """Representation of a Xiaomi/Aqara Smoke Sensor."""

    def __init__(
        self,
        gateway,
        device,
        attr,
    ):
        """Initialize the Xiaomi/Aqara Button Switch."""
        self._state = False
        self._chip_temperature = None
        self._density = None
        self._fw_ver = None
        self._lqi = None
        self._voltage = None
        super().__init__(gateway, device, attr)

    @property
    def extra_state_attributes(self):
        """Return the state attributes."""
        attrs = {
            ATTR_CHIP_TEMPERATURE: self._chip_temperature,
            ATTR_DENSITY: self._density,
            ATTR_FW_VER: self._fw_ver,
            ATTR_LQI: self._lqi,
            ATTR_VOLTAGE: self._voltage,
        }
        return attrs

    def update(self, data: dict = None):
        """ update smoke sensor """

        for key, value in data.items():
            if key == SMOKE_DENSITY:
                self._density = int(value)
            if key == CHIP_TEMPERATURE:
                self._chip_temperature = value
            if key == VOLTAGE:
                self._voltage = format(
                    float(value) / 1000, '.3f') if isinstance(
                    value, (int, float)) else None
            if key == FW_VER:
                self._fw_ver = value
            if key == LQI:
                self._lqi = value
            if key == self._attr:
                custom = self.hass.data[DATA_CUSTOMIZE].get(self.entity_id)
                if not custom.get(CONF_INVERT_STATE):
                    self._state = bool(value)
                else:
                    self._state = not value

        self.schedule_update_ha_state()


class GatewayButtonSwitch(GatewayBinarySensor, BinarySensorEntity):
    """ Xiaomi/Aqara Button Switch """

    def __init__(
        self,
        gateway,
        device,
        attr,
    ):
        """Initialize the Xiaomi/Aqara Button Switch."""
        self._state = False
        self._battery = None
        self._chip_temperature = None
        self._lqi = None
        self._voltage = None
        self.is_metric = False
        if device['model'] == 'lumi.sensor_switch':
            self.is_metric = True
        super().__init__(gateway, device, attr)

    @property
    def state(self):
        """return state."""
        return self._state

    @property
    def icon(self):
        """return icon."""
        return 'hass:radiobox-blank'

    @property
    def extra_state_attributes(self):
        """Return the state attributes."""
        attrs = {
            ATTR_BATTERY_LEVEL: self._battery,
            ATTR_CHIP_TEMPERATURE: self._chip_temperature,
            ATTR_LQI: self._lqi,
            ATTR_VOLTAGE: self._voltage,
        }
        return attrs

    def update(self, data: dict = None):
        # pylint: disable=too-many-branches
        """update Button Switch."""
        for key, value in data.items():
            if key == BATTERY:
                self._battery = value
            if key == CHIP_TEMPERATURE:
                if self.is_metric:
                    self._chip_temperature = format(
                        (int(value) - 32) * 5 / 9, '.2f') if isinstance(
                        value, (int, float)) else None
                else:
                    self._chip_temperature = value
            if key == VOLTAGE:
                self._voltage = format(
                    float(value) / 1000, '.3f') if isinstance(
                    value, (int, float)) else None
            if key == LQI:
                self._lqi = value

        for key, value in data.items():
            if ":" in key:
                value = int(key.split(":")[1])
                key = key.split(":")[0]

            if key == 'button':
                if 'voltage' in data:
                    return
                data[self._attr] = BUTTON.get(
                    value, 'unknown')
                break
            if key.startswith('button_both'):
                data[self._attr] = key + '_' + BUTTON_BOTH.get(
                    value, 'unknown')
                break
            if key.startswith('button'):
                data[self._attr] = key + '_' + BUTTON.get(
                    value, 'unknown')
                break

        if self._attr in data:
            self._state = data[self._attr]
            self.async_write_ha_state()

            # repeat event from Aqara integration
            self.hass.bus.async_fire('xiaomi_aqara.click', {
                'entity_id': self.entity_id, 'click_type': self._state
            })

            # time.sleep(.1)

            # self._state = ''

            # reset the state to empty after 0.1 second
            self.hass.loop.call_later(.1, self.reset_state)

        self.schedule_update_ha_state()


class GatewayAction(GatewayBinarySensor, BinarySensorEntity):
    """ Xiaomi/Aqara Action Cube """

    def __init__(
        self,
        gateway,
        device,
        attr,
    ):
        """Initialize the Xiaomi/Aqara Action Cube."""
        self._state = False
        self._battery = None
        self._chip_temperature = None
        self._lqi = None
        self._voltage = None
        self._rotate_angle = None
        self.with_rotation = False
        if (device['model'] in ('lumi.remote.rkba01', 'lumi.switch.rkna01',
                'lumi.remote.cagl01', 'lumi.remote.cagl02')):
            self.with_rotation = True
        if device['model'] == 'lumi.motion.agl04':
            self.is_metric = True
        super().__init__(gateway, device, attr)

    @property
    def state(self):
        """return state."""
        return self._state

    @property
    def icon(self):
        """return icon."""
        return 'hass:radiobox-blank'

    @property
    def extra_state_attributes(self):
        """Return the state attributes."""
        self._attrs[ATTR_BATTERY_LEVEL] = self._battery
        self._attrs[ATTR_CHIP_TEMPERATURE] = self._chip_temperature
        self._attrs[ATTR_LQI] = self._lqi
        self._attrs[ATTR_VOLTAGE] = self._voltage

        if self.with_rotation:
            self._attrs[ATTR_ANGLE] = self._rotate_angle
        return self._attrs

    def update(self, data: dict = None):
        # pylint: disable=too-many-branches
        """update Button Switch."""
        if self.with_rotation:
            self._rotate_angle = None
        for key, value in data.items():
            if key == BATTERY:
                self._battery = value
            if key == CHIP_TEMPERATURE:
                if self.is_metric:
                    self._chip_temperature = format(
                        (int(value) - 32) * 5 / 9, '.2f') if isinstance(
                        value, (int, float)) else None
                else:
                    self._chip_temperature = value
            if key == VOLTAGE:
                self._voltage = format(
                    float(value) / 1000, '.3f') if isinstance(
                    value, (int, float)) else None
            if key == LQI:
                self._lqi = value

            # skip tilt and wait tilt_angle
            if key == 'vibration' and value != 2:
                data[self._attr] = VIBRATION.get(value, 'unknown')
                break
            if key == 'tilt_angle':
                data = {'vibration': 2, 'angle': value, self._attr: 'tilt'}
                break
            if key == 'rotate_angle':
                rotation = BUTTON.get(data.get('button', 0), 'unknown')
                duration = data.get('action_duration', 'unknown')
                if rotation != 'unknown':
                    data = {'duration': duration,
                            'angle': value, self._attr: rotation}
                self._rotate_angle = value
                break
            if key == 'triple_click':
                data = {'triple_click': value, self._attr: 'triple'}
                break
            if key == 'action':
                if 'voltage' in data:
                    return
                data[self._attr] = CUBE.get(value, 'unknown')
                break
            if key.startswith('action'):
                data[self._attr] = key + '_' + CUBE.get(value, 'unknown')
                break
            if key in ('mode', 'vibration_level', 'detect_interval',
                    'vibrate_intensity_level', 'report_interval_level'):
                self._attrs[key] = value
                break
            if key.startswith('scense'):
                data[self._attr] = key + '_' + str(value)
                break

        if self._attr in data:
            self._state = data[self._attr]
            self.async_write_ha_state()

            # repeat event from Aqara integration
            self.hass.bus.async_fire('xiaomi_aqara.click', {
                'entity_id': self.entity_id, 'click_type': self._state
            })

            # reset the state to empty after 0.1 second
            self.hass.loop.call_later(.1, self.reset_state)

        self.schedule_update_ha_state()


# guess door/lock/latch state from 'door' attr
# True means open or unlocked
# False means closed or locked
STATES_FROM_DOOR = {
    2: {"door": True, "lock": True, "latch": True},  # The door is not closed
    3: {"door": False, "lock": True, "latch": True},  # The door is not locked
    4: {"door": False, "lock": False, "latch": True},  # The door is locked
    5: {"door": False, "lock": True, "latch": False},  # The door is auti-locked
    6: {"door": False, "lock": True, "latch": True},  # The door is unlocked
    7: {"door": False, "lock": False, "latch": False},  # The door is locked and auti-locked
}


class GatewayLockDoorState(GatewayBinarySensor):
    """
    Door state of an Aqara Door Lock.
    _attr: 'door_state'
    """

    # Get door state from 'door_state' attr
    # True means open, False means closed
    DOOR_STATE_MAP = {
        0: True,  # Door is open
        1: False,  # Door is closed
        2: True,  # Door is not close
        4: True,  # Lock is damaged
        5: True,  # Door is concealed
    }

    @property
    def device_class(self):
        return BinarySensorDeviceClass.DOOR

    def update(self, data: dict = None):
        if "lock" in data:
            value = data["lock"]
            if value in GatewayLockDoorState.DOOR_STATE_MAP:
                self._state = GatewayLockDoorState.DOOR_STATE_MAP[value]
                self.async_write_ha_state()
        elif "door" in data:
            value = data["door"]
            if value in STATES_FROM_DOOR:
                self._state = STATES_FROM_DOOR[value]["door"]
                self.async_write_ha_state()


class GatewayLockLockState(GatewayBinarySensor):
    """
    Lock state of an Aqara Door Lock.
    _attr: 'auto locking' or 'lock by handle'
    """

    @property
    def device_class(self):
        return BinarySensorDeviceClass.LOCK

    def update(self, data: dict = None):
        if self._attr in data:  # _attr: 'auto locking' or 'lock by handle'
            self._state = not data[self._attr]  # 1: Locked
            self.async_write_ha_state()
        elif "door" in data:
            value = data["door"]
            if value in STATES_FROM_DOOR:
                self._state = STATES_FROM_DOOR[value]["lock"]
                self.async_write_ha_state()


class GatewayLockLatchState(GatewayBinarySensor):
    """
    Latch state of an Aqara Door Lock.
    _attr: 'latch_state'
    """

    @property
    def device_class(self):
        return BinarySensorDeviceClass.LOCK

    def update(self, data: dict = None):
        if self._attr in data:  # _attr: 'latch_state'
            self._state = not data[self._attr]  # 0: Unlocked 1: Locked
            self.async_write_ha_state()
        elif "door" in data:
            value = data["door"]
            if value in STATES_FROM_DOOR:
                self._state = STATES_FROM_DOOR[value]["latch"]
                self.async_write_ha_state()
