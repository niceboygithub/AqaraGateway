"""Support for Xiaomi curtain."""
from typing import Any

from homeassistant.components.cover import (
    CoverEntity,
    CoverEntityFeature,
)
from homeassistant.const import (
    ATTR_BATTERY_LEVEL,
    STATE_CLOSING,
    STATE_OPENING,
    STATE_UNKNOWN
)
from homeassistant.helpers.restore_state import RestoreEntity

from . import GatewayGenericDevice
from .core.gateway import Gateway
from .core.const import (
    ATTR_FW_VER,
    ATTR_LQI,
    ATTR_CHIP_TEMPERATURE,
    BATTERY,
    CHIP_TEMPERATURE,
    DOMAIN,
    FW_VER,
    LQI,
    RUN_STATES,
)

try:
    from homeassistant.components.cover import CoverEntityStateAttribute, CoverServiceArgument
except ImportError:  # Older Core without platform enums
    ATTR_CURRENT_POSITION = "current_position"
    ATTR_CURRENT_TILT_POSITION = "current_tilt_position"
    ATTR_POSITION = "position"
    ATTR_TILT_POSITION = "tilt_position"
else:
    ATTR_CURRENT_POSITION = CoverEntityStateAttribute.CURRENT_POSITION
    ATTR_CURRENT_TILT_POSITION = CoverEntityStateAttribute.CURRENT_TILT_POSITION
    ATTR_POSITION = CoverServiceArgument.POSITION
    ATTR_TILT_POSITION = CoverServiceArgument.TILT_POSITION

ATTR_POLARITY = 'polarity'
ATTR_MOTOR_STROKE = 'motor stroke'
ATTR_CHARGING_STATUS = 'charging status'
ATTR_WORKING_TIME = 'working time'
POLARITY = 'polarity'
POSITION = 'position'
TILT_POSITION = 'tilt_position'
CHARGING_STATUS = 'charging_status'
WORKING_TIME = 'working_time'
MOTOR_STROKE = 'motor_stroke'
RUN_STATE = 'run_state'

CHARGING_STATUS_ = {0: "Not Charging", 1: "Charging", 2: "Stop Charging", 3: "Charging Failure"}
MOTOR_STROKES = {0: "No stroke", 1: "The stroke has been set"}

DEVICES_WITH_BATTERY = ['lumi.curtain.acn002', 'lumi.curtain.acn003', 'lumi.curtain.agl001']


async def async_setup_entry(hass, config_entry, async_add_entities):
    """Perform the setup for Xiaomi devices."""
    def setup(gateway: Gateway, device: dict, attr: str):
        if device['model'] == 'lumi.curtain.acn002':
            async_add_entities([AqaraRollerShadeE1(gateway, device, attr)])
        elif device['model'] == 'lumi.curtain.acn011':
            async_add_entities([AqaraVerticalBlindsController(gateway, device, attr)])
        elif device['model'] == 'lumi.curtain.acn010':
            async_add_entities([AqaraCurtainMotorC4(gateway, device, attr)])
        else:
            if device.get('mi_spec') or device['model'] == 'lumi.airer.acn001':
                async_add_entities([XiaomiCoverMIOT(gateway, device, attr)])
            else:
                async_add_entities([XiaomiGenericCover(gateway, device, attr)])

    aqara_gateway: Gateway = hass.data[DOMAIN][config_entry.entry_id]
    aqara_gateway.add_setup('cover', setup)


async def async_unload_entry(hass, entry):
    # pylint: disable=unused-argument
    """ unload entry """
    return True


class XiaomiGenericCover(GatewayGenericDevice, CoverEntity, RestoreEntity):
    """Representation of a XiaomiGenericCover."""

    def __init__(self, gateway, device, atrr):
        """Initialize the XiaomiGenericCover."""
        self._pos = None
        self._state = None
        self._chip_temperature = None
        self._fw_ver = None
        self._lqi = None
        self._polarity = None
        self._motor_stroke = None
        self._charging_status = None
        self._working_time = None
        if device['model'] in DEVICES_WITH_BATTERY:
            self._battery = None

        device["domain"] = "cover"
        super().__init__(gateway, device, atrr)

    async def async_added_to_hass(self):
        """Run when entity about to be added to hass."""
        if (last_state := await self.async_get_last_state()) is not None:
            self._pos = last_state.attributes.get(ATTR_CURRENT_POSITION)
            self._attrs[ATTR_CURRENT_POSITION] = self._pos
        await super().async_added_to_hass()

    @property
    def current_cover_position(self):
        """Return the current position of the cover."""
        return self._attrs.get(ATTR_CURRENT_POSITION)

    @property
    def is_opening(self):
        """Return if the cover is opening."""
        return self._state == STATE_OPENING

    @property
    def is_closing(self):
        """Return if the cover is closing."""
        return self._state == STATE_CLOSING

    @property
    def is_closed(self) -> bool | None:
        """Return if the cover is closed."""
        if (position := self.current_cover_position) is None:
            return None
        return position == 0

    def update(self, data: dict = None):
        """ update state """
        for key, value in data.items():
            if key == BATTERY:
                if hasattr(self, "_battery"):
                    self._battery = value
            if key == CHIP_TEMPERATURE:
                self._chip_temperature = value
            if key == FW_VER or key == 'back_version':
                self._fw_ver = value
            if key == LQI:
                self._lqi = value
            if key == POLARITY:
                self._polarity = value
            if key == MOTOR_STROKE:
                self._motor_stroke = MOTOR_STROKES.get(value)
            if key == CHARGING_STATUS:
                self._charging_status = CHARGING_STATUS_.get(value)
            if key == WORKING_TIME:
                self._working_time = value
            if key == POSITION:
                self._pos = value
            if key == RUN_STATE:
                self._state = RUN_STATES.get(value, STATE_UNKNOWN)

        self.schedule_update_ha_state()

    def close_cover(self, **kwargs):
        """Close the cover."""
        self.gateway.send(self.device, {'position': 0})

    def open_cover(self, **kwargs):
        """Open the cover."""
        self.gateway.send(self.device, {'position': 100})

    def stop_cover(self, **kwargs):
        """Stop the cover."""
        self.gateway.send(self.device, {'motor': 2})

    def set_cover_position(self, **kwargs):
        """Move the cover to a specific position."""
        position = kwargs.get(ATTR_POSITION)
        self.gateway.send(self.device, {'position': position})

    @property
    def extra_state_attributes(self):
        """Return the state attributes."""
        self._attrs[ATTR_CURRENT_POSITION] = self._pos
        self._attrs[ATTR_CHIP_TEMPERATURE] = self._chip_temperature
        self._attrs[ATTR_FW_VER] = self._fw_ver
        self._attrs[ATTR_LQI] = self._lqi
        self._attrs[ATTR_POLARITY] = self._polarity
        self._attrs[ATTR_MOTOR_STROKE] = self._motor_stroke
        self._attrs[ATTR_CHARGING_STATUS] = self._charging_status
        self._attrs[ATTR_WORKING_TIME] = self._working_time
        if hasattr(self, "_battery"):
            self._attrs[ATTR_BATTERY_LEVEL] = self._battery
        return self._attrs


class XiaomiCoverMIOT(XiaomiGenericCover):
    def open_cover(self, **kwargs):
        self.gateway.send(self.device, {'motor': 2})

    def close_cover(self, **kwargs):
        self.gateway.send(self.device, {'motor': 1})

    def stop_cover(self, **kwargs):
        self.gateway.send(self.device, {'motor': 0})

    def open_cover_tilt(self, **kwargs: Any) -> None:
        """Open the cover tilt."""
        self.gateway.send(self.device, {'motor': 5})

    def close_cover_tilt(self, **kwargs: Any) -> None:
        """Close the cover tilt."""
        self.gateway.send(self.device, {'motor': 6})


class AqaraRollerShadeE1(XiaomiGenericCover):
    """ Aqara Roller Shade E1 (lumi.curtain.acn002) """

    _attr_supported_features = (
        CoverEntityFeature.OPEN
        | CoverEntityFeature.CLOSE
        | CoverEntityFeature.SET_POSITION
        | CoverEntityFeature.STOP
        | CoverEntityFeature.OPEN_TILT
        | CoverEntityFeature.CLOSE_TILT
    )

    def __init__(self, gateway, device, atrr):
        super().__init__(gateway, device, atrr)
        self._mi_mode = True if device.get('mi_spec') else False

    def stop_cover(self, **kwargs):
        if self._mi_mode:
            self.gateway.send(self.device, {'motor': 0})
        else:
            self.gateway.send(self.device, {'motor': 2})

    def open_cover_tilt(self, **kwargs: Any) -> None:
        """Open the cover tilt."""
        if self._mi_mode:
            self.gateway.send(self.device, {'motor': 4})
        else:
            self.gateway.send(self.device, {'motor': 6})

    def close_cover_tilt(self, **kwargs: Any) -> None:
        """Close the cover tilt."""
        if self._mi_mode:
            self.gateway.send(self.device, {'motor': 3})
        else:
            self.gateway.send(self.device, {'motor': 5})


class AqaraVerticalBlindsController(XiaomiGenericCover):

    _attr_supported_features: CoverEntityFeature = (
        CoverEntityFeature.OPEN
        | CoverEntityFeature.CLOSE
        | CoverEntityFeature.STOP
        | CoverEntityFeature.SET_POSITION
        | CoverEntityFeature.OPEN_TILT
        | CoverEntityFeature.CLOSE_TILT
        | CoverEntityFeature.STOP_TILT
        | CoverEntityFeature.SET_TILT_POSITION
    )

    _tilt_angle: int | None = None  # -90~90

    async def async_added_to_hass(self):
        """Run when entity about to be added to hass."""
        if (last_state := await self.async_get_last_state()) is not None:
            if (tilt_position := last_state.attributes.get(ATTR_CURRENT_TILT_POSITION)) is not None:  # 0~100
                self._tilt_angle = 90 - (tilt_position / 100 * 90)
        await super().async_added_to_hass()

    def update(self, data: dict = None):
        """ update state """
        if TILT_POSITION in data:
            value = data[TILT_POSITION]  # value is -90~90
            self._tilt_angle = value
        if POSITION in data:
            # clear `opening` or `closing` when receiving `position`
            self._state = STATE_UNKNOWN
        super().update(data)

    @property
    def current_cover_tilt_position(self) -> int | None:
        """Return current position of cover tilt.

        None is unknown, 0 is closed, 100 is fully open.
        """
        if self._tilt_angle is None:
            return None
        return int((90 - abs(self._tilt_angle)) / 90 * 100)

    def open_cover_tilt(self, **kwargs: Any) -> None:
        """Open the cover tilt."""
        self.gateway.send(self.device, {'tilt_position': 0})

    def close_cover_tilt(self, **kwargs: Any) -> None:
        """Close the cover tilt."""
        self.gateway.send(self.device, {'tilt_position': -90})

    def set_cover_tilt_position(self, **kwargs):
        """Move the cover tilt to a specific position."""
        tilt_position = kwargs.get(ATTR_TILT_POSITION)  # 0~100
        if (self._tilt_angle or 0) >= 0:
            self.gateway.send(self.device, {'tilt_position': 90 - (tilt_position / 100 * 90)})  # 0~90
        else:
            self.gateway.send(self.device, {'tilt_position': (tilt_position / 100 * 90) - 90})  # -90~0

    def stop_cover_tilt(self, **kwargs: Any) -> None:
        self.gateway.send(self.device, {'tilt_motor': 2})


class AqaraCurtainMotorC4(XiaomiGenericCover):
    """Aqara curtain motor C4 (lumi.curtain.acn010)."""

    def __init__(self, gateway, device, atrr):
        if atrr == 'motor':
            self._attr_supported_features = (
                CoverEntityFeature.OPEN
                | CoverEntityFeature.CLOSE
                | CoverEntityFeature.STOP
            )
        else:
            self._attr_supported_features = (
                CoverEntityFeature.OPEN
                | CoverEntityFeature.CLOSE
                | CoverEntityFeature.SET_POSITION
            )
        super().__init__(gateway, device, atrr)

    def update(self, data: dict = None):
        """Update only the matching state for this entity."""
        payload = {}
        data = data or {}

        if self._attr == 'motor':
            if RUN_STATE in data:
                payload[RUN_STATE] = data[RUN_STATE]
        elif self._attr == 'ch0_motor':
            if 'ch0_position' in data:
                payload[POSITION] = data['ch0_position']
            if 'ch0_run_state' in data:
                payload[RUN_STATE] = data['ch0_run_state']
        elif self._attr == 'ch1_motor':
            if 'ch1_position' in data:
                payload[POSITION] = data['ch1_position']
            if 'ch1_run_state' in data:
                payload[RUN_STATE] = data['ch1_run_state']

        super().update(payload)

    def close_cover(self, **kwargs):
        """Close the cover."""
        if self._attr == 'motor':
            self.gateway.send(self.device, {'motor': 0})
        else:
            self.gateway.send(self.device, {self._attr: 0})

    def open_cover(self, **kwargs):
        """Open the cover."""
        if self._attr == 'motor':
            self.gateway.send(self.device, {'motor': 1})
        else:
            self.gateway.send(self.device, {self._attr: 100})

    def stop_cover(self, **kwargs):
        """Stop the cover."""
        if self._attr == 'motor':
            self.gateway.send(self.device, {'motor': 2})

    def set_cover_position(self, **kwargs):
        """Move the cover to a specific position."""
        if self._attr == 'motor':
            return None
        position = kwargs.get(ATTR_POSITION)
        self.gateway.send(self.device, {self._attr: position})
