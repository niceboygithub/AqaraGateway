"""Support for Xiaomi Aqara sensors."""
from datetime import timedelta

from homeassistant.util.dt import now, parse_datetime, utc_from_timestamp
from homeassistant.const import (
    ATTR_BATTERY_LEVEL,
    ATTR_VOLTAGE,
    EntityCategory,
    STATE_PROBLEM,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.components.sensor import RestoreSensor
from homeassistant.helpers.restore_state import RestoreEntity

from . import DOMAIN, GatewayGenericDevice
from .core.gateway import Gateway
from .core.utils import CLUSTERS, Utils
from .core.const import (
    ICONS,
    UNITS,
    ATTR_CHIP_TEMPERATURE,
    ATTR_LQI,
    BATTERY,
    BACK_VERSION,
    CHIP_TEMPERATURE,
    LQI,
    LOAD_POWER,
    POWER,
    VOLTAGE,
    ATTR_FW_VER,
    ATTR_NOTIFICATION,
    ATTR_LOCK_STATUS,
    ATTR_LATCH_STATUS,
    ATTR_LI_BATTERY,
    ATTR_LI_BATTERY_TEMP,
    LOCK_STATE,
    LOCK_STATUS,
    LOCK_STATUS_TYPE,
    LATCH_STATUS_TYPE,
    LATCH_STATUS,
    LI_BATTERY,
    LI_BATTERY_TEMP,
    APPROACHING_DISTANCE,
    DETECTING_REGION,
    EXITS_ENTRANCES_REGION,
    INTERFERENCE_REGION,
    MONITORING_MODE,
    REVERTED_MODE,
    ATTR_APPROACHING_DISTANCE,
    ATTR_DETECTING_REGION,
    ATTR_EXITS_ENTRANCES_REGION,
    ATTR_INTERFERENCE_REGION,
    ATTR_MONITORING_MODE,
    ATTR_REVERTED_MODE
    )
from .core.lock_data import (
    WITH_LI_BATTERY,
    SUPPORT_ALARM,
    SUPPORT_DOORBELL,
    SUPPORT_CAMERA,
    SUPPORT_WIFI,
    LOCK_NOTIFICATION,
    DEVICE_MAPPINGS,
    )


async def async_setup_entry(hass, entry, async_add_entities):
    """ setup config entry """
    def setup(gateway: Gateway, device: dict, attr: str):
        if attr == 'gateway':
            async_add_entities([GatewayStats(gateway, device, attr)])
        elif attr == 'zigbee':
            async_add_entities([ZigbeeStats(gateway, device, attr)])
        elif attr == 'last_seen':
            async_add_entities([GatewayLastSeenSensor(gateway, device, attr)])
        elif attr == 'gas density':
            async_add_entities([GatewayGasSensor(gateway, device, attr)])
        elif attr == 'lock':
            async_add_entities([GatewayLockSensor(gateway, device, attr)])
        elif attr == 'key_id':
            async_add_entities([GatewayKeyIDSensor(gateway, device, attr)])
        elif attr == 'lock_event':
            async_add_entities([GatewayLockEventSensor(gateway, device, attr)])
        elif attr in ('hear_rate', 'breath_rate', 'body_movements'):
            async_add_entities([GatewaySleepMonitorSensor(gateway, device, attr)])
        elif attr == 'illuminance':
            if (device['type'] == 'gateway' and
                    Utils.gateway_illuminance_supported(device['model'])):
                async_add_entities([GatewaySensor(gateway, device, attr)])
            elif device['type'] == 'zigbee':
                async_add_entities([GatewaySensor(gateway, device, attr)])
        elif attr == 'movements':
            async_add_entities([GatewayMoveSensor(gateway, device, attr)])
        elif attr == 'occupancy_region':
            async_add_entities([GatewayOccupancyRegionSensor(gateway, device, attr)])
        else:
            async_add_entities([GatewaySensor(gateway, device, attr)])

    aqara_gateway: Gateway = hass.data[DOMAIN][entry.entry_id]
    aqara_gateway.add_setup('sensor', setup)


async def async_unload_entry(hass, entry):
    # pylint: disable=unused-argument
    """ unload entry """
    return True


class GatewaySensor(GatewayGenericDevice, RestoreSensor):
    """ Xiaomi/Aqara Sensors """

    def __init__(
        self,
        gateway,
        device,
        attr,
    ):
        """Initialize the Xiaomi/Aqara Sensors."""
        self._state = False
        self._restored_unit = None
        self.is_metric = False
        self.with_attr = bool(device['type'] not in (
            'gateway', 'zigbee')) and bool(attr not in (
                'key_id', 'battery', 'power', 'consumption'))

        if self.with_attr:
            self._battery = None
            self._chip_temperature = None
            self._lqi = None
            self._voltage = None

        if attr == 'consumption':
            self._attr_state_class = 'total_increasing'
        elif attr in UNITS:
            self._attr_state_class = 'measurement'

        device["domain"] = "sensor"
        super().__init__(gateway, device, attr)

    async def async_added_to_hass(self):
        """Restore last known sensor state across HA restarts."""
        await RestoreEntity.async_added_to_hass(self)
        if self._state is None:
            is_numeric = self._attr in UNITS or self._attr == 'consumption'
            last_sensor_data = await self.async_get_last_sensor_data()
            if (
                last_sensor_data is not None
                and last_sensor_data.native_value is not None
            ):
                self._state = last_sensor_data.native_value
                if last_sensor_data.native_unit_of_measurement is not None:
                    self._restored_unit = last_sensor_data.native_unit_of_measurement

            last_state = await self.async_get_last_state()
            if (
                self._state is None
                and not is_numeric
                and last_state is not None
                and last_state.state not in (None, '', STATE_UNKNOWN, STATE_UNAVAILABLE)
            ):
                if self.device_class == 'timestamp':
                    parsed = parse_datetime(last_state.state)
                    if parsed is not None and parsed.tzinfo is not None:
                        self._state = parsed
                else:
                    self._state = last_state.state

            if self.with_attr and last_state is not None and last_state.attributes:
                self._battery = last_state.attributes.get(ATTR_BATTERY_LEVEL, self._battery)
                self._lqi = last_state.attributes.get(ATTR_LQI, self._lqi)
                self._voltage = last_state.attributes.get(ATTR_VOLTAGE, self._voltage)
                self._chip_temperature = last_state.attributes.get(
                    ATTR_CHIP_TEMPERATURE, self._chip_temperature
                )
        await super().async_added_to_hass()

    async def async_will_remove_from_hass(self) -> None:
        """Unregister from RestoreEntity and gateway updates."""
        await RestoreEntity.async_will_remove_from_hass(self)
        await super().async_will_remove_from_hass()

    @property
    def native_value(self):
        """Return native sensor value."""
        return self._state

    @property
    def device_class(self):
        """return device class."""
        if "consumption" == self._attr:
            return "energy"
        return self._attr

    @property
    def native_unit_of_measurement(self):
        """Return native unit of measurement."""
        if self._restored_unit is not None:
            return self._restored_unit
        return UNITS.get(self._attr)

    @property
    def icon(self):
        """return icon."""
        return ICONS.get(self._attr)

    @property
    def extra_state_attributes(self):
        """Return the state attributes."""
        if self.with_attr:
            attrs = {
                ATTR_BATTERY_LEVEL: self._battery,
                ATTR_LQI: self._lqi,
                ATTR_VOLTAGE: self._voltage,
                ATTR_CHIP_TEMPERATURE: self._chip_temperature,
            }
            return attrs
        return None

    def update(self, data: dict = None):
        """update sensor."""
        for key, value in data.items():
            if self.with_attr:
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
            if self._attr == POWER and LOAD_POWER in data:
                self._state = data[LOAD_POWER]
                self._restored_unit = None
            if self._attr == key:
                self._state = data[key]
                self._restored_unit = None
        self.async_write_ha_state()


class GatewayLastSeenSensor(GatewaySensor):
    """Last seen timestamp for Aqara devices."""
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_entity_registry_enabled_default = False

    def __init__(self, gateway, device, attr):
        """Initialize the last seen sensor."""
        super().__init__(gateway, device, attr)
        self._state = None

    @property
    def device_class(self):
        """return device class."""
        # don't use const to support older Hass version
        return 'timestamp'

    @property
    def available(self):
        """return available."""
        return True

    @property
    def icon(self):
        """return icon."""
        return 'mdi:clock-outline'

    def update(self, data: dict = None):
        """update last seen timestamp."""
        self._state = now()
        self.async_write_ha_state()


class GatewayGasSensor(GatewaySensor):
    """ Xiaomi/Aqara Gas sensor """
    def update(self, data: dict = None):
        """update sensor."""
        if 'gas' in data:
            self._state = data['gas']
            self._restored_unit = None
        self.async_write_ha_state()


class GatewayStats(GatewaySensor):
    """ Aqara Gateway status """
    _state = None
    _attrs = None

    @property
    def device_class(self):
        """return device class."""
        # don't use const to support older Hass version
        return 'timestamp'

    @property
    def available(self):
        """return available."""
        return True

    async def async_added_to_hass(self):
        """add to hass."""
        self.gateway.add_update('lumi.0', self.update)
        self.gateway.add_stats('lumi.0', self.update)
        # update available when added to Hass
        self.update()

    async def async_will_remove_from_hass(self) -> None:
        """remove from hass."""
        self.gateway.remove_update('lumi.0', self.update)
        self.gateway.remove_stats('lumi.0', self.update)

    def update(self, data: dict = None):
        """update gateway stats."""
        # empty data - update state to available time
        if not data:
            self._state = now() if self.gateway.available else None
        else:
            self._attrs.update(data)

        self.async_write_ha_state()


class ZigbeeStats(GatewaySensor):
    """ Aqara Gateway Zigbee status """
    last_seq1 = None
    last_seq2 = None
    _attrs = None
    _state = None

    @property
    def device_class(self):
        """device class."""
        # don't use const to support older Hass version
        return 'timestamp'

    @property
    def available(self):
        """return available."""
        return True

    async def async_added_to_hass(self):
        """add to hass."""
        if not self._attrs:
            ieee = '0x' + self.device['did'][5:].rjust(16, '0').upper()
            self._attrs = {
                'ieee': ieee,
                'nwk': None,
                'msg_received': 0,
                'msg_missed': 0,
                'unresponsive': 0,
                'last_missed': 0,
            }

        self.gateway.add_stats(self._attrs['ieee'], self.update)

    async def async_will_remove_from_hass(self) -> None:
        """remove from hass."""
        self.gateway.remove_stats(self._attrs['ieee'], self.update)

    def update(self, data: dict = None):
        """update zigbee states."""
        if 'sourceAddress' in data:
            self._attrs['nwk'] = data['sourceAddress']
            self._attrs['link_quality'] = data['linkQuality']
            self._attrs['rssi'] = data['rssi']

            cid = int(data['clusterId'], 0)
            self._attrs['last_msg'] = cluster = CLUSTERS.get(cid, cid)

            self._attrs['msg_received'] += 1

            # For some devices better works APSCounter, for other - sequence
            # number in payload. Sometimes broken messages arrived.
            try:
                new_seq1 = int(data['APSCounter'], 0)
                raw = data['APSPlayload']
                manufact_spec = int(raw[2:4], 16) & 4
                new_seq2 = int(raw[8:10] if manufact_spec else raw[4:6], 16)
                if self.last_seq1 is not None:
                    miss = min(
                        (new_seq1 - self.last_seq1 - 1) & 0xFF,
                        (new_seq2 - self.last_seq2 - 1) & 0xFF
                    )
                    self._attrs['msg_missed'] += miss
                    self._attrs['last_missed'] = miss
                    if miss:
                        self.debug(
                            f"Msg missed: {self.last_seq1} => {new_seq1}, "
                            f"{self.last_seq2} => {new_seq2}, {cluster}"
                        )
                self.last_seq1 = new_seq1
                self.last_seq2 = new_seq2

            except:
                pass

            self._state = now()

        elif 'parent' in data:
            ago = timedelta(seconds=data.pop('ago'))
            self._state = now() - ago
            self._attrs.update(data)

        elif data.get('deviceState') == 17:
            self._attrs['unresponsive'] += 1

        self.schedule_update_ha_state()


class GatewayLockSensor(GatewaySensor):
    # pylint: disable=too-many-instance-attributes
    """Representation of a Aqara Lock."""

    def __init__(self, gateway, device, attr):
        """Initialize the Aqara lock device."""
        super().__init__(gateway, device, attr)
        self._features = DEVICE_MAPPINGS[self.device['model']]
        self._battery = None
        self._fw_ver = None
        self._li_battery = None
        self._li_battery_temperature = None
        self._lqi = None
        self._voltage = None
        self._state = None
        self._notification = "Unknown"
        self._lock_status = None
        self._latch_status = None

    @property
    def icon(self):
        """Return the icon of the sensor."""
        return ICONS.get(self._attr)

    @property
    def device_class(self):
        """Return the class of this device."""
        return "lock_state"

    @property
    def extra_state_attributes(self):
        """Return the state attributes."""
        attrs = {
            ATTR_BATTERY_LEVEL: self._battery,
            ATTR_FW_VER: self._fw_ver,
            ATTR_LQI: self._lqi,
            ATTR_VOLTAGE: self._voltage,
            ATTR_LOCK_STATUS: self._lock_status,
            ATTR_LATCH_STATUS: self._latch_status,
            ATTR_NOTIFICATION: self._notification,
        }
        if self._features & WITH_LI_BATTERY:
            attrs[ATTR_LI_BATTERY] = self._li_battery
            attrs[ATTR_LI_BATTERY_TEMP] = self._li_battery_temperature
        return attrs

    def update(self, data: dict = None):
        """ update lock state """
        # handle available change
        for key, value in data.items():
            if key == BATTERY:
                self._battery = value
            if key == BACK_VERSION:
                self._fw_ver = value
            if key == LI_BATTERY:
                self._li_battery = value
            if key == LI_BATTERY_TEMP:
                self._li_battery_temperature = value / 10
            if key == LQI:
                self._lqi = value
            if key == VOLTAGE:
                self._voltage = format(
                    float(value) / 1000, '.3f') if isinstance(
                    value, (int, float)) else None
            if key == LATCH_STATUS:
                self._latch_status = LATCH_STATUS_TYPE.get(
                    str(value), str(value))
            if key in LOCK_NOTIFICATION:
                notify = LOCK_NOTIFICATION[key]
                self._notification = notify.get(
                    str(value), None) if notify.get(
                    str(value), None) else notify.get("default")
            if key == self._attr:
                self._state = LOCK_STATE.get(str(value), STATE_PROBLEM)
                self._lock_status = LOCK_STATUS_TYPE.get(
                    str(value), str(value))
        self.async_write_ha_state()


class GatewayKeyIDSensor(GatewaySensor):
    """Representation of a Aqara Lock Key ID."""

    @property
    def icon(self):
        """Return the icon of the sensor."""
        return ICONS.get(self._attr)

    @property
    def device_class(self):
        """Return the class of this device."""
        return None

    def update(self, data: dict = None):
        """ update lock state """
        # handle available change
        for key, value in data.items():
            if (key == self._attr or "unlock by" in key):
                self._state = value
        self.async_write_ha_state()


class GatewayLockEventSensor(GatewaySensor):
    """Representation of a Aqara Lock Event."""

    @property
    def icon(self):
        """Return the icon of the sensor."""
        return ICONS.get(self._attr)

    @property
    def device_class(self):
        """Return the class of this device."""
        return None

    def update(self, data: dict = None):
        """ update lock state """
        # handle available change
        for key, value in data.items():
            if key in LOCK_NOTIFICATION:
                notify = LOCK_NOTIFICATION[key]
                self._state = notify.get(str(value), None) if notify.get(
                    str(value), None) else notify.get("default")

        self.async_write_ha_state()


class GatewaySleepMonitorSensor(GatewaySensor):
    """Representation of a Aqara Sleep Monitor."""
    # pylint: disable=too-many-instance-attributes

    @property
    def icon(self):
        """Return the icon of the sensor."""
        return ICONS.get(self._attr)

    @property
    def device_class(self):
        """Return the class of this device."""
        return None

    def update(self, data: dict = None):
        """ update sleep monitor state """
        # handle available change
        for key, value in data.items():
            if key == self._attr:
                self._state = value

        self.async_write_ha_state()


class GatewayMoveSensor(GatewaySensor):
    """Representation of a Aqara Moving Sensor."""
    # pylint: disable=too-many-instance-attributes

    @property
    def icon(self):
        """Return the icon of the sensor."""
        return ICONS.get(self._attr)

    @property
    def device_class(self):
        """Return the class of this device."""
        return "moving"

    def update(self, data: dict = None):
        """ update move state """
        # handle available change
        for key, value in data.items():
            if key == self._attr:
                self._state = value

        if self._attr in data:
            self._state = data[self._attr]
            self.async_write_ha_state()

            # repeat event from Aqara integration
            self.hass.bus.async_fire('xiaomi_aqara.click', {
                'entity_id': self.entity_id, 'click_type': self._state
            })

        self.schedule_update_ha_state()


class GatewayOccupancyRegionSensor(GatewaySensor):
    """Representation of a Aqara Occupancy Region Sensor."""
    # pylint: disable=too-many-instance-attributes
    def __init__(self, gateway, device, attr):
        """Initialize the Aqara lock device."""
        super().__init__(gateway, device, attr)
        self._chip_temperature = None
        self._lqi = None
        self._state = None
        self._approaching_distance = None
        self._detecting_region = None
        self._exits_entrances_region = None
        self._interference_region = None
        self._monitoring_mode = None
        self._reverted_mode = None

    @property
    def icon(self):
        """Return the icon of the sensor."""
        return "mdi:square-opacity"

    @property
    def device_class(self):
        """Return the class of this device."""
        return "moving"

    def update(self, data: dict = None):
        """ update move state """
        # handle available change
        for key, value in data.items():
            if key == APPROACHING_DISTANCE:
                self._approaching_distance = value
            if key == DETECTING_REGION:
                self._detecting_region = value
            if key == EXITS_ENTRANCES_REGION:
                self._exits_entrances_region = value
            if key == INTERFERENCE_REGION:
                self._interference_region = value
            if key == MONITORING_MODE:
                self._monitoring_mode = value
            if key == REVERTED_MODE:
                self._reverted_mode = value
            if key == CHIP_TEMPERATURE:
                self._chip_temperature = value
            if key == LQI:
                self._lqi = value
            if key == self._attr:
                self._state = value

        if self._attr in data:
            self._state = data[self._attr]
            self.async_write_ha_state()

    @property
    def extra_state_attributes(self):
        """Return the state attributes."""
        attrs = {
            ATTR_LQI: self._lqi,
            ATTR_CHIP_TEMPERATURE: self._chip_temperature,
            ATTR_APPROACHING_DISTANCE: self._approaching_distance,
            ATTR_DETECTING_REGION: self._detecting_region,
            ATTR_EXITS_ENTRANCES_REGION: self._exits_entrances_region,
            ATTR_INTERFERENCE_REGION: self._interference_region,
            ATTR_MONITORING_MODE: self._monitoring_mode,
            ATTR_REVERTED_MODE: self._reverted_mode
        }
        return attrs
