""" Aqara Gateway """
import asyncio
# pylint: disable=broad-except
import logging
import socket
import time
import json
import re
from typing import Optional
from random import randint
from paho.mqtt.client import Client, MQTTMessage
from datetime import datetime

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import Event, HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.const import CONF_NAME, CONF_PASSWORD, CONF_HOST, MAJOR_VERSION, MINOR_VERSION
from homeassistant.components.light import ATTR_HS_COLOR, ATTR_RGB_COLOR, ATTR_BRIGHTNESS

from .shell import (
    TelnetShell,
    TelnetShellG2H,
    TelnetShellE1,
    TelnetShellG3,
    TelnetShellM2POE
)
from .utils import DEVICES, Utils, GLOBAL_PROP
from .initial_state import InitialStateSync
from .const import (
    CONF_MODEL,
    CONF_VRF_UNITS,
    DOMAIN,
    SIGMASTAR_MODELS,
    REALTEK_MODELS,
    SUPPORTED_MODELS,
    MD5_MOSQUITTO_ARMV7L,
    MD5_MOSQUITTO_NEW_ARMV7L,
    MD5_MOSQUITTO_G2HPRO_ARMV7L,
    MD5_MOSQUITTO_MIPSEL,
    VRF_MODELS,
    VRF_DIP_MIN,
    VRF_DIP_MAX
)

_LOGGER = logging.getLogger(__name__)


def _parse_gateway_json(raw, filename: str):
    """Extract and parse JSON returned through the gateway Telnet shell."""

    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", errors="replace")

    raw = str(raw).replace("\r", "").strip()

    if not raw:
        raise ValueError("Empty response while reading {}".format(filename))

    # Telnet may include an echoed command, prompt, or other shell output.
    json_start = raw.find("{")
    json_end = raw.rfind("}")

    if json_start == -1 or json_end == -1 or json_end < json_start:
        raise ValueError(
            "No complete JSON object found in {}; raw={!r}".format(
                filename,
                raw[:300]
            )
        )

    json_text = raw[json_start:json_end + 1]

    try:
        return json.loads(json_text)
    except json.JSONDecodeError as exc:
        raise ValueError(
            "Invalid JSON from {}: {}; json_start={!r}".format(
                filename,
                exc,
                json_text[:300]
            )
        ) from exc

class Gateway:
    # pylint: disable=too-many-instance-attributes, unused-argument
    """ Aqara Gateway """

    main_task: asyncio.Task | None = None  # for HA < 2023.3

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, config: dict):
        """Initialize the Xiaomi/Aqara device."""
        self.hass = hass
        self.host = entry.options[CONF_HOST]
        self.options = entry.options
        # if mqtt server connected
        self.enabled = False
        self.available = False
        self._stopping = False

        self._config_entry = entry

        self._mqttc = Client()
        self._mqttc.on_connect = self.on_connect
        self._mqttc.on_disconnect = self.on_disconnect
        self._mqttc.on_message = self.on_message

        self._debug = self.options.get('debug', '')  # for fast access
        self.parent_scan_interval = (-1 if self.options.get('parent') is None
                                        else self.options['parent'])
        self.default_devices = config['devices'] if config else None

        self.devices = {}
        self.updates = {}
        self._initial_state = InitialStateSync(self, GLOBAL_PROP)
        self.setups = {}
        self._extra_state_attributes = {}
        self._info_ts = None
        self._gateway_did = ''
        self._model = self.options.get(CONF_MODEL, '')  # long model, will replace to short later
        self.cloud = 'aiot'  # for fast access

    @property
    def device(self):
        """ get device """
        return self.devices[list(self.devices)[0]]
#        return self.devices['lumi.0']

    def registry_device(self, mac):
        """Look up a device belonging to this gateway's config entry."""
        registry = dr.async_get(self.hass)
        identifier = (DOMAIN, mac)
        if hasattr(registry, "async_get_device_by_identifier"):
            return registry.async_get_device_by_identifier(
                identifier, config_entry_id=self._config_entry.entry_id
            )
        return registry.async_get_device(identifiers={identifier})

    def gateway_link(self):
        """Resolve the gateway even when a child entity is added first."""
        mac = self.device["mac"]
        registry = dr.async_get(self.hass)
        if not hasattr(registry, "async_get_device_by_identifier"):
            return {"via_device": (DOMAIN, mac)}
        parent = self.registry_device(mac)
        if parent is None:
            parent = registry.async_get_or_create(
                config_entry_id=self._config_entry.entry_id,
                identifiers={(DOMAIN, mac)},
                name=self.device.get("device_name"),
            )
        return {"via_device_id": parent.id}

    def remove_device(self, did):
        """Remove the reported Zigbee device only from this gateway."""
        if not isinstance(did, str) or not did.startswith("lumi.") or not did[5:]:
            return
        device = self.registry_device("0x" + did[5:])
        if device is not None:
            dr.async_get(self.hass).async_remove_device(device.id)

    def add_update(self, did: str, handler):
        """Add handler to device update event."""
        self.updates.setdefault(did, []).append(handler)
        self._initial_state.handler_added(did, handler)

    def remove_update(self, did: str, handler):
        """remove update"""
        self.updates.setdefault(did, []).remove(handler)
        self._initial_state.handler_removed(did, handler)

    def add_setup(self, domain: str, handler):
        """Add hass device setup funcion."""
        self.setups[domain] = handler

    def debug(self, message: str):
        """ deubug function """
        if 'true' in self._debug:
            _LOGGER.debug(f"{self.host}: {message}")

    def stop(self):
        """ stop function """
        self._stopping = True
        self._initial_state.stop()
        self.enabled = False

        if self.main_task:  # HA < 2023.3
            self.main_task.cancel()

    async def _async_lifecycle_io(self, function, *args):
        """Keep lifecycle lock ownership until even a cancelled worker drains."""
        work = asyncio.ensure_future(self.hass.async_add_executor_job(function, *args))
        try:
            return await asyncio.shield(work)
        except asyncio.CancelledError:
            while not work.done():
                try:
                    await asyncio.shield(work)
                except asyncio.CancelledError:
                    continue
                except Exception:
                    break
            if not work.cancelled():
                work.exception()
            raise

    async def async_connect(self):
        """Serialize the first MQTT connection with startup/reconnect."""
        if getattr(self, "_stopping", False):
            return
        lock = getattr(self, "_async_run_lock", None)
        if lock is None:
            lock = self._async_run_lock = asyncio.Lock()
        async with lock:
            if not getattr(self, "_stopping", False):
                await self._async_connect_startup()

    async def _async_connect_startup(self):
        """Connect to the host. Does not process messages yet."""
        result: int | None = None
        try:
            result = await self._async_lifecycle_io(
                self._mqttc.connect,
                self.host
            )
        except OSError as err:
            _LOGGER.error(
                f"Failed to connect to MQTT server {self.host} due to exception: {err}")

        if result is not None and result != 0:
            _LOGGER.error(
                f"Failed to connect to MQTT server: {self.host}"
            )

        if getattr(self, "_stopping", False):
            return
        await self._async_lifecycle_io(self._mqttc.loop_start)
        if not getattr(self, "_stopping", False):
            self.enabled = True

    async def async_disconnect(self):
        """Stop the MQTT client."""
        self._stopping = True
        self._initial_state.stop()
        self.enabled = False
        self.available = False
        lock = getattr(self, "_async_run_lock", None)
        if lock is None:
            lock = self._async_run_lock = asyncio.Lock()
        async with lock:
            # Join lifecycle I/O before final loop_stop so it cannot restart later.
            await self._async_lifecycle_io(self._mqttc.loop_stop)
            self.available = False

    def start(self):
        if getattr(self, "_stopping", False):
            return
        hass = self.hass
        config_entry = self._config_entry
        if (MAJOR_VERSION, MINOR_VERSION) >= (2023, 3):
            config_entry.async_create_background_task(hass, self.async_run(), f"{DOMAIN} gateway.async_run")
        else:
            self.main_task = hass.loop.create_task(self.async_run())

    async def async_run(self):
        """Serialize startup/reconnect while keeping network I/O off the loop."""
        if getattr(self, "_stopping", False):
            return
        lock = getattr(self, "_async_run_lock", None)
        if lock is None:
            lock = self._async_run_lock = asyncio.Lock()
        async with lock:
            if not getattr(self, "_stopping", False):
                await self._async_run_startup()

    async def _async_run_startup(self):
        """Discover devices on startup and retain existing devices on reconnect."""
        telnetshell = False
        if "telnet" not in self.hass.data[DOMAIN]:
            self.hass.data[DOMAIN]["telnet"] = []
        if "mqtt" not in self.hass.data[DOMAIN]:
            self.hass.data[DOMAIN]["mqtt"] = []

        while not telnetshell and not self.devices and not getattr(self, "_stopping", False):
            port_open = await self._async_lifecycle_io(self._check_port, 23)
            if getattr(self, "_stopping", False):
                return
            if not port_open:
                if self.host in self.hass.data[DOMAIN]["telnet"]:
                    self.hass.data[DOMAIN]["telnet"].remove(self.host)
                _LOGGER.error(f"Can not connecto the telnet of the gateway ({self.host})!")
                await asyncio.sleep(30)
                continue

            devices = await self._async_lifecycle_io(self._prepare_gateway, True)
            if getattr(self, "_stopping", False):
                return
            if isinstance(devices, list):
                telnetshell = True
                if len(devices) >= 1:
                    self._gw_topic = "gw/{}/".format(devices[0]['mac'][2:].upper())
                await self.async_setup_devices(devices)
                if getattr(self, "_stopping", False):
                    return
                break
            await asyncio.sleep(30)

        if telnetshell:
            if self.host not in self.hass.data[DOMAIN]["telnet"]:
                self.hass.data[DOMAIN]["telnet"].append(self.host)

        while not self.available and not getattr(self, "_stopping", False):
            await self._async_lifecycle_io(self._mqttc.loop_stop)
            if getattr(self, "_stopping", False):
                return
            connected = await self._async_lifecycle_io(self._mqtt_connect)
            if getattr(self, "_stopping", False):
                return
            if not connected:
                if self.host in self.hass.data[DOMAIN]["mqtt"]:
                    self.hass.data[DOMAIN]["mqtt"].remove(self.host)
                prepared = await self._async_lifecycle_io(self._prepare_gateway)
                if getattr(self, "_stopping", False):
                    return
                if not prepared:
                    _LOGGER.error(f"Can not connecto the mqtt of the gateway ({self.host})!")
                    await asyncio.sleep(30)
                    continue

            await self._async_lifecycle_io(self._mqttc.loop_start)
            if getattr(self, "_stopping", False):
                return
            self.available = True
#            self._mqttc.loop_forever()

        if self.available:
            if self.host not in self.hass.data[DOMAIN]["mqtt"]:
                self.hass.data[DOMAIN]["mqtt"].append(self.host)

    def _mqtt_connect(self) -> bool:
        try:
            self._mqttc.reconnect()
            return True
        except Exception:
            return False

    def _check_port(self, port: int):
        """Check if gateway port open."""
        skt = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            skt.settimeout(5)
            return skt.connect_ex((self.host, port)) == 0
        except OSError:
            return False
        finally:
            skt.close()

    @staticmethod
    def _parse_device_conf(raw: str) -> dict:
        """Parse miio device.conf key-value lines."""
        return dict(re.findall(r"^([A-Za-z0-9_]+)=([^\r\n]*)", raw, re.MULTILINE))

    def _get_shell(self, device_name: str) -> TelnetShell:
        """ get shell according to the model
        """
        if (("g2h pro" in device_name) or ("g3" in device_name) or
                ("g5 pro" in device_name) or ("m100" in device_name) or
                ("m200" in device_name) or ("g410" in device_name)):
            shell = TelnetShellG3(self.host,
                                        self.options.get(CONF_PASSWORD, ''))
        elif "g2h" in device_name:
            shell = TelnetShellG2H(self.host,
                                    self.options.get(CONF_PASSWORD, ''))
        elif "e1" in device_name:
            shell = TelnetShellE1(self.host,
                                    self.options.get(CONF_PASSWORD, ''))
        elif (("m2 2022" in device_name) or ("m1s 2022" in device_name) or
                ("m3" in device_name) or ("m1s gen2" in device_name) or
                ("v1" in device_name)):
            shell = TelnetShellM2POE(self.host,
                                    self.options.get(CONF_PASSWORD, ''))
        elif "m1s" in device_name:
            shell = TelnetShell(self.host,
                                    self.options.get(CONF_PASSWORD, ''))
        else:
            shell = TelnetShell(self.host,
                                    self.options.get(CONF_PASSWORD, ''))
        return shell

    def _prepare_gateway(self, get_devices: bool = False):
        """Launching the required utilities on the hub, if they are not already
        running.
        """
        try:
            device_name = Utils.get_device_name(self._model).lower()
            if len(device_name) <= 1:
                shell = TelnetShell(self.host,
                                        self.options.get(CONF_PASSWORD, ''))
                device_name = shell.get_model()
                shell.close()
            shell = self._get_shell(device_name)

            shell.login()

            processes = shell.get_running_ps("mosquitto")
            public_mosquitto = shell.check_public_mosquitto()

            if not public_mosquitto and "/data/bin/mosquitto" not in processes:
                self.debug("mosquitto is not running as public!")
                shell.run_public_mosquitto(self._model)
                processes = shell.get_running_ps("mosquitto")

            if "mosquitto" not in processes:
                if not public_mosquitto:
                    if "/data/bin/mosquitto" not in processes:
                        shell.run_public_mosquitto(self._model)

            if get_devices:
                devices = self._get_devices(shell)
                shell.close()
                return devices
            return True

        except (ConnectionRefusedError, socket.timeout):
            return False

        except Exception as expt:
            self.debug("Can't read devices: {}".format(expt))
            return False

    def _get_devices(self, shell):
        """Load devices info for Coordinator, Zigbee and Mesh."""
        devices = []

        try:
            # 1. Read coordinator info
            value = {}
            version_g2h = ""
            build_num_g2h = ""
            prop_raw = shell.get_prop("")

            data = re.search(r"\[sys\.zb_coordinator\\]: \[([a-zA-Z0-9.-]+)\]", prop_raw)
            zb_coordinator = data.group(1) if data else shell.get_prop("sys.zb_coordinator")
            data = re.search(r"\[persist\.sys\.model\]: \[([a-zA-Z0-9.-]+)\]", prop_raw)
            model = data.group(1) if data else shell.get_prop("persist.sys.model")
            if len(model) < 1:
                data = re.search(r"\[ro\.sys\.model\]: \[([a-zA-Z0-9.-]+)\]", prop_raw)
                model = data.group(1) if data else shell.get_prop("ro.sys.model")
            if len(model) < 1:
                device_conf = self._parse_device_conf(
                    str(shell.read_file('/mnt/config/miio/device.conf')))
                did = device_conf.get('did', '')
                model = device_conf.get('model', '')
            if len(zb_coordinator) >= 1:
                coordinator_path = zb_coordinator
                raw = shell.read_file(coordinator_path, with_newline=False)
                data = re.search(r"\[persist\.sys\.did\]: \[([a-zA-Z0-9.-]+)\]", prop_raw)
                did = data.group(1) if data else shell.get_prop("persist.sys.did")
                data = re.search(r"\[persist\.sys\.model\]: \[([a-zA-Z0-9.-]+)\]", prop_raw)
                model = data.group(1) if data else shell.get_prop("ro.sys.model")
            elif any(name in model for name in [
                    'lumi.gateway', 'lumi.aircondition',
                    'lumi.camera.gwpagl01', 'lumi.camera.agl001',
                    'lumi.camera.acn003', 'lumi.camera.acn008', 'lumi.camera.acn009',
                    'lumi.camera.acn010', 'lumi.camera.acn011', 'lumi.gateway.agl011']):
                coordinator_path = '/data/zigbee/coordinator.info'
                raw = shell.read_file(
                    coordinator_path, with_newline=False)
                data = re.search(r"\[persist\.sys\.did\]: \[([a-zA-Z0-9.-]+)\]", prop_raw)
                did = data.group(1) if data else shell.get_prop("persist.sys.did")
                data = re.search(r"\[persist\.sys\.model\]: \[([a-zA-Z0-9.-]+)\]", prop_raw)
                model = data.group(1) if data else shell.get_prop("persist.sys.model")
            elif any(name in model for name in ['lumi.camera.gwagl02', 'lumi.camera.gwag03']):
                raw = str(shell.read_file('/mnt/config/miio/device.conf'))
                if len(raw) <= 1:
                    raw = str(shell.read_file('/mnt/config/miio/device.conf'))
                device_conf = self._parse_device_conf(raw)
                did = device_conf.get('did', '')
                model = device_conf.get('model', '')
                raw = str(shell.read_file('/etc/build.prop'))
                if len(raw) >= 1:
                    data = re.search(r"ro.sys.fw_ver=([0-9]+).+", raw)
                    version_g2h = data.group(1) if data else ''
                    data = re.search(r"ro.sys.build_num=([0-9]+).+", raw)
                    build_num_g2h = data.group(1) if data else ''
                coordinator_path = '/mnt/config/zigbee/coordinator.info'
                raw = shell.read_file(
                    coordinator_path, with_newline=False)
            else:
                raw = shell.read_file(
                    '/data/zigbee/coordinator.info', with_newline=False)
                data = re.search(r"\[persist\.sys\.did\]: \[([a-zA-Z0-9.-]+)\]", prop_raw)
                did = data.group(1) if data else shell.get_prop("persist.sys.did")
                data = re.search(r"\[ro\.sys\.model\]: \[([a-zA-Z0-9.-]+)\]", prop_raw)
                model = data.group(1) if data else shell.get_prop("ro.sys.model")
            value = _parse_gateway_json(raw, coordinator_path)
            devices = [{
                'coordinator': 'lumi.0',
                'did': did,
                'model': model,
                'mac': value['mac'],
                'manufacturer': value['manufacturer'],
                'channel': value['channel'],
                'cloudLink': value['cloudLink'],
                'debugStatus': value.get('debugStatus', 0),
                'type': 'gateway',
            }]

            if len(prop_raw) >= 1:
                data = re.search(r"\[ro\.sys\.model\]: \[([a-zA-Z0-9.-]+)\]", prop_raw)
                hw_model = data.group(1) if data else shell.get_prop("ro.sys.model")
                data = re.search(r"\[ro\.sys\.fw_ver\]: \[([a-zA-Z0-9.-]+)\]", prop_raw)
                version = data.group(1) if data else shell.get_prop("ro.sys.fw_ver")
                data = re.search(r"\[ro\.sys\.build_num\]: \[([a-zA-Z0-9.-]+)\]", prop_raw)
                build_num = data.group(1) if data else shell.get_prop("ro.sys.build_num")
                data = re.search(r"\[ro\.sys\.vendor\]: \[([a-zA-Z0-9.-]+)\]", prop_raw)
                device_manufacturer = data.group(1) if data else shell.get_prop("ro.sys.vendor")
                data = re.search(r"\[persist\.sys\.zb_ver\]: \[([a-zA-Z0-9.-]+)\]", prop_raw)
                zb_ver = data.group(1) if data else shell.get_prop("persist.sys.zb_ver")
                data = re.search(r"\[persist\.sys\.sn\]: \[([a-zA-Z0-9.-]+)\]", prop_raw)
                serial_number = data.group(1) if data else shell.get_prop("persist.sys.sn")
                data = re.search(r"\[persist\.sys\.miio_mac\]: \[([a-zA-Z0-9.-]+)\]", prop_raw)
                mac = data.group(1) if data else shell.get_prop("persist.sys.miio_mac")

                if len(device_manufacturer) >= 1:
                    devices[0]['device_manufacturer'] = f"{device_manufacturer}"
                if len(hw_model) >= 1:
                    devices[0]['hw_version'] = f"{hw_model}"
                if len(version) >= 1 and len(build_num) >= 1:
                    devices[0]['sw_version'] = f"{version}_{build_num}"
                elif len(version_g2h) >=1 and len(build_num_g2h) >= 1:
                    devices[0]['sw_version'] = f"{version_g2h}_{build_num_g2h}"
                if len(zb_ver) >= 1:
                    devices[0]['sw_version'] = f"{devices[0]['sw_version']}.{zb_ver}"
                if len(serial_number) >= 1:
                    devices[0]['serial_number'] = f"{serial_number}"
                if len(mac) >= 1:
                    devices[0]['mac'] = f"{mac}"

            self._model = model

            # zigbee devices
            data = re.search(r"\[sys\.zb_device\]: \[([a-zA-Z0-9.-]+)\]", prop_raw)
            zb_device = data.group(1) if data else shell.get_prop("sys.zb_device")
            if len(zb_device) >= 1:
                device_info_path = zb_device
                raw = shell.read_file(zb_device, with_newline=False)
            else:
                device_info_path = '{}/zigbee/device.info'.format(Utils.get_info_store_path(self._model))
                if not shell.file_exist(device_info_path):
                    device_info_path = '/mnt/config/zigbee/device.info'
                raw = shell.read_file(device_info_path)

            value = _parse_gateway_json(raw, device_info_path)
            dev_info = value.get("devInfo", 'null') or []
            if not Utils.gateway_is_aiot_only(model):
                self.cloud = shell.get_prop("persist.sys.cloud")

            for dev in dev_info:
                model = dev['model']
                desc = Utils.get_device(model, self.cloud)
                # skip unknown model
                if desc is None:
                    self.debug("{} has an unsupported model: {}".format(
                        dev['did'], model
                    ))
                    continue
                device = {
                    'coordinator': 'lumi.0',
                    'did': dev['did'],
                    'mac': dev['mac'],
                    'model': dev['model'],
                    'type': 'zigbee',
                    'zb_ver': dev.get('zb_ver', "1.2"),
                    'model_ver': dev['model_ver'],
                    'status': dev['status']
                }
                devices.append(device)
        except Exception as e:
            self.debug("Can't get devices: {}".format(e))

        return devices

    async def async_setup_devices(self, devices: list):
        """Add devices to hass."""
        for device in devices:
            if getattr(self, "_stopping", False):
                return
            timeout = 300
            if device['type'] in ('gateway', 'zigbee'):
                desc = Utils.get_device(device['model'], self.cloud)
                if not desc:
                    self.debug("Unsupported model: {}".format(device))
                    continue

                device.update(desc)

                # update params from config
                default_config = (
                        self.default_devices.get(device['mac']) or
                        self.default_devices.get(device['did'])
                )

                if default_config:
                    device.update(default_config)

                # Dynamically inject VRF climate params based on config
                if device['model'] in VRF_MODELS:
                    vrf_units = self.options.get(CONF_VRF_UNITS, [])
                    for idx_0, unit_id in enumerate(vrf_units):
                        if unit_id < VRF_DIP_MIN or unit_id > VRF_DIP_MAX:
                            continue
                        zone = idx_0 + 1  # 1-based zone index
                        device['params'].extend([
                            [f'0.{unit_id}.85',
                             f'current_temperature_{zone}',
                             f'current_temperature_{zone}', None],
                            [f'1.{unit_id}.85',
                             f'target_temperature_{zone}',
                             f'target_temperature_{zone}', None],
                            [f'4.{unit_id}.85',
                             f'power_{zone}',
                             f'power_{zone}', None],
                            [f'14.{unit_id}.85',
                             f'fan_mode_{zone}',
                             f'fan_mode_{zone}', None],
                            [f'14.{unit_id + 139}.85',
                             f'mode_{zone}',
                             f'mode_{zone}', None],
                            [f'4.{unit_id}.85',
                             'ac_state',
                             f'climate {zone}', 'climate'],
                        ])

                self.devices[device['did']] = device

                if device['type'] == 'zigbee':
                    last_seen_timeout = 300
                    while 'sensor' not in self.setups and last_seen_timeout > 0 and not getattr(self, "_stopping", False):
                        await asyncio.sleep(1)
                        last_seen_timeout = last_seen_timeout - 1
                    if getattr(self, "_stopping", False):
                        return
                    if 'sensor' in self.setups:
                        self.setups['sensor'](self, device, 'last_seen')

                for param in (device['params'] or device['mi_spec']):
                    if getattr(self, "_stopping", False):
                        return
                    domain = param[3]
                    if not domain:
                        continue

                    # wait domain init
                    while domain not in self.setups and timeout > 0 and not getattr(self, "_stopping", False):
                        await asyncio.sleep(1)
                        timeout = timeout - 1
                    if getattr(self, "_stopping", False):
                        return
                    attr = param[2]
                    if (attr in ('illuminance', 'light') and
                            device['type'] == 'gateway'):
                        self._gateway_did = device['did']

                    self.setups[domain](self, device, attr)

            if self.options.get('stats'):
                while 'sensor' not in self.setups and not getattr(self, "_stopping", False):
                    await asyncio.sleep(1)
                if getattr(self, "_stopping", False):
                    return
                self.setups['sensor'](self, device, device['type'])

    def add_stats(self, ieee: str, handler):
        """ add gateway stats """
        self._extra_state_attributes[ieee] = handler

        if self.parent_scan_interval > 0:
            self._info_ts = time.time() + 5

    def remove_stats(self, ieee: str, handler):
        """ remove gateway stats """
        self._extra_state_attributes.pop(ieee)

    def process_gateway_stats(self, payload: dict = None):
        """ process gateway status """
        # empty payload - update available state
        self.debug(f"gateway <= {payload or self.available}")

        if 'lumi.0' not in self._extra_state_attributes:
            return

        if payload:
            data = {}
            for param in payload:
                if 'networkUp' in param:
                    # {"networkUp":false}
                    data = {
                        'network_pan_id': param['value'].get('networkPanId'),
                        'radio_tx_power': param['value'].get('radioTxPower'),
                        'radio_channel': param['value'].get('radioChannel'),
                    }
                elif 'free_mem' in param:
                    seconds = param['value']['run_time']
                    hours, mintues, seconds = seconds // 3600, seconds % 3600 // 60, seconds % 60
                    data = {
                        'free_mem': param['value']['free_mem'],
                        'load_avg': param['value']['load_avg'],
                        'rssi': -param['value']['rssi'],
                        'uptime': "{:02}:{:02}:{:02}".format(
                            hours, mintues, seconds),
                    }

                prop = None
                if 'res_name' in param:
                    if param['res_name'] in GLOBAL_PROP:
                        prop = GLOBAL_PROP[param['res_name']]
                if prop == 'report':
                    report_list = param['value'].split(',')
                    stat = {}
                    for item in report_list:
                        stat = iter(item.split(
                            ':', 1) if 'time' in item else item.lstrip(
                                ).strip().split(' '))
                        data.update(dict(zip(stat, stat)))
            device_name = Utils.get_device_name(self._model).lower()
            shell = self._get_shell(device_name)
            shell.login()
            raw = shell.read_file('{}/zigbee/networkBak.info'.format(
                Utils.get_info_store_path(self._model)), with_newline=False)
            shell.close()
            if len(raw) >= 1:
                value = json.loads(raw)
                data.update(value)

        self._extra_state_attributes['lumi.0'](data)

    def on_connect(self, client, userdata, flags, ret):
        # pylint: disable=unused-argument
        """ on connect to mqtt server """
        if getattr(self, "_stopping", False):
            return
        self._mqttc.subscribe("#")
        self.hass.loop.call_soon_threadsafe(self._initial_state.connected)
        self.available = True
        if self.host not in self.hass.data[DOMAIN]["mqtt"]:
            self.hass.data[DOMAIN]["mqtt"].append(self.host)
#        self.process_gateway_stats()

    def on_disconnect(self, client, userdata, ret):
        # pylint: disable=unused-argument
        """ on disconnect to mqtt server """
        self.hass.loop.call_soon_threadsafe(self._handle_disconnect)

    def _handle_disconnect(self):
        """Handle the Paho callback on HA's loop and track reconnect work."""
        if self.host in self.hass.data[DOMAIN]["mqtt"]:
            self.hass.data[DOMAIN]["mqtt"].remove(self.host)
        self._initial_state.disconnected()
        self.available = False
#        self.process_gateway_stats()
        if not getattr(self, "_stopping", False):
            self.start()

    def on_message(self, client: Client, userdata, msg: MQTTMessage):
        self.hass.loop.call_soon_threadsafe(self._on_message, msg)

    def _on_message(self, msg: MQTTMessage):
        # pylint: disable=unused-argument
        """ on getting messages from mqtt server """

        topic = msg.topic
        if topic == 'broker/ping':
            return

        if 'mqtt' in self._debug:
            try:
                self.debug("MQTT on_message: {} {}".format(
                    topic, msg.payload.decode()))
            except UnicodeDecodeError:
                self.debug("MQTT on_message: {}".format(topic))
                self.debug(msg.payload)

        if topic == 'log/camera':
            return

        try:
            json.loads(msg.payload)
        except ValueError:
            self.debug("Decoding JSON failed")
            return

        if topic == 'zigbee/send':
            payload = json.loads(msg.payload)
            self._process_message(payload)
        elif topic == 'ioctl/send':
            payload = json.loads(msg.payload)
            self._process_message(payload)
        elif topic == 'ioctl/recv':
            payload = json.loads(msg.payload)
            self._process_message(payload)
        elif topic == 'debug/host':
            payload = json.loads(msg.payload)
            self._process_message(payload)

    def _process_devices_info(self, prop, value):
        if prop == 'removed_did' and value:
            self.remove_device(value)
            if isinstance(value, dict) and value['did'] in self.devices:
                self.devices.pop(value['did'], None)
            if isinstance(value, str) and value in self.devices:
                self.devices.pop(value, None)
            return

        if prop == 'paring' and value == 0:
            device_name = Utils.get_device_name(self._model).lower()
            shell = self._get_shell(device_name)
            shell.login()
            zb_device = shell.get_prop("sys.zb_device")
            if len(zb_device) >= 1:
                raw = shell.read_file(zb_device, with_newline=False)
            else:
                raw = shell.read_file('{}/zigbee/device.info'.format(
                    Utils.get_info_store_path(self._model)), with_newline=False)

            shell.close()
            value = json.loads(raw)
            dev_info = value.get("devInfo", 'null') or []
            for dev in dev_info:
                model = dev['model']
                desc = Utils.get_device(model, self.cloud)
                # skip unknown model
                if desc is None:
                    self.debug("{} has an unsupported model: {}".format(
                        dev['did'], model
                    ))
                    continue

                if prop == 'paring':
                    if dev['did'] not in self.devices:
                        device = {
                            'coordinator': 'lumi.0',
                            'did': dev['did'],
                            'mac': dev['mac'],
                            'model': dev['model'],
                            'type': 'zigbee',
                            'zb_ver': dev.get('zb_ver', "1.2"),
                            'model_ver': dev['model_ver'],
                            'status': dev['status']
                        }
                        self.hass.create_task(self.async_setup_devices([device]))
                        break

    def _process_message(self, data: dict):
        # pylint: disable=too-many-branches, too-many-statements
        # pylint: disable=too-many-return-statements

        data = self._initial_state.filter_incoming(data)
        if data is None:
            return
        if data['cmd'] == 'heartbeat':
            # don't know if only one item
            if len(data['params']) < 1:
                return
            data = data['params'][0]
            pkey = 'res_list'
        elif data['cmd'] == 'report':
            pkey = 'params' if 'params' in data else 'mi_spec'
        elif data['cmd'] in ('write_rsp', 'read_rsp'):
            pkey = 'results' if 'results' in data else 'mi_spec'
        elif data['cmd'] == 'write_ack':
            return
        elif data['cmd'] == 'behaved':
            return
        elif data['cmd'] == 'control':
            data['did'] = 'lumi.0'
            pkey = 'control'
        else:
            _LOGGER.warning("Unsupported cmd: {}".format(data))
            return

        if pkey == 'mi_spec' and pkey not in data:
            return

        did = data['did']

        if did == 'lumi.0':
            device = self.devices.get(self._gateway_did, None)
            if pkey in ('results', 'params'):
                for param in data[pkey]:
                    if param.get('error_code', 0) != 0:
                        continue
                    prop = param.get('res_name', None)
                    if prop in GLOBAL_PROP:
                        prop = GLOBAL_PROP[prop]
                    elif device:
                        prop = next((
                            p[2] for p in (device['params'])
                            if p[0] == prop
                        ), prop)
                    if prop in ('removed_did', 'paring'):
                        self._process_devices_info(
                            prop, param.get('value', None))
#                        self._handle_device_remove({})
                        return
                    payload = {}
                    if (prop in ('illuminance', 'light', 'added_device')
                            and self._gateway_did in self.updates):
                        payload[prop] = param.get('value')
                        for handler in self.updates[self._gateway_did]:
                            handler(payload)
                        return
            elif pkey in ('control'):
                payload = {}
                if data.get('type', '') == 'rgb' and data.get('from', '') != 'ha':
                    brightness = int(max(data['data']['blue'], data['data']['green'], data['data']['red']) / 255 * 100)
                    payload[ATTR_HS_COLOR] = hex(int(
                        data['data']['blue'] + data['data']['green'] * 256 + data['data']['red'] * 65536))
                    payload[ATTR_RGB_COLOR] = (data['data']['red'], data['data']['green'], data['data']['blue'])
                    payload[ATTR_BRIGHTNESS] = brightness
                    for handler in self.updates[self._gateway_did]:
                        handler(payload)
                elif data.get('from', '') != 'ha':
                    _LOGGER.warning("Unsupported cmd: {}".format(data))
                return


            self.process_gateway_stats(data[pkey])

            return

        # skip without updates callback
        if did not in self.updates:
            return

        device = self.devices.get(did, None)
        if device is None:
            return
        time_stamp = time.time()

        payload = {}

        # convert codes to names
        for param in data[pkey]:
            if param.get('error_code', 0) != 0:
                continue

            if 'res_name' in param:
                prop = param['res_name']
            elif 'piid' in param:
                prop = f"{param['siid']}.{param['piid']}"
            elif 'eiid' in param:
                prop = f"{param['siid']}.{param['eiid']}"
            else:
                _LOGGER.warning("Unsupported param: %s", data)
                return

            # For VRF devices, prefer device-specific params over
            # GLOBAL_PROP to avoid resource ID collisions (e.g.
            # 4.10.85 mapped to 'channel_1_decoupled' globally but
            # means 'power_3' for VRF).
            if device.get('model') in VRF_MODELS:
                device_prop = next((
                    p[2] for p in (device['params'] or device['mi_spec'])
                    if p[0] == prop
                ), None)
                if device_prop is not None:
                    prop = device_prop
                elif prop in GLOBAL_PROP:
                    prop = GLOBAL_PROP[prop]
            elif prop in GLOBAL_PROP:
                prop = GLOBAL_PROP[prop]
            else:
                prop = next((
                    p[2] for p in (device['params'] or device['mi_spec'])
                    if p[0] == prop
                ), prop)

            # https://github.com/Koenkk/zigbee2mqtt/issues/798
            # https://www.maero.dk/aqara-temperature-humidity-pressure-sensor-teardown/
            if prop == 'temperature':
                if device['model'] == 'lumi.airmonitor.acn01' and self.cloud == 'miot' or device['model'] == 'aqara.tow_w.acn001':
                    payload[prop] = param['value']
                elif -4000 < param['value'] < 12500:
                        payload[prop] = param['value'] / 100.0
            elif prop == 'humidity':
                if device['model'] == 'lumi.airmonitor.acn01' and self.cloud == 'miot':
                    payload[prop] = param['value']
                elif 0 <= param['value'] <= 10000:
                    payload[prop] = param['value'] / 100.0
            elif prop == 'pressure':
                payload[prop] = param['value'] / 100.0
            elif prop == 'battery':
                # I do not know if the formula is correct, so battery is more
                # important than voltage
                payload[prop] = Utils.fix_xiaomi_battery(param['value'])
            elif prop == 'voltage':
                payload[prop] = Utils.fix_xiaomi_voltage(param['value'])
            elif prop == 'alive' and param['value']['status'] == 'offline':
                if not self.options.get('noffline', False):
                    device['online'] = False
            elif prop == 'angle':
                # xiaomi cube 100 points = 360 degrees
                payload[prop] = param['value'] * 4
            elif prop == 'duration':
                # xiaomi cube
                payload[prop] = param['value'] / 1000.0
            elif prop in ('power'):
                payload[prop] = round(param['value'], 2)
            elif prop in ('consumption'):
                payload[prop] = round(param['value'], 2) / 1000.0
            elif 'value' in param:
                value = param['value']
                # Strip control characters from VRF string values
                if isinstance(value, str):
                    value = value.rstrip('\x00\x08\b')
                payload[prop] = value
            elif 'arguments' in param:
                if prop == 'motion':
                    payload[prop] = 1
                else:
                    payload[prop] = param['arguments']

        self.debug("{} {} <= {} [{}]".format(
            device['did'], device['model'], payload, time_stamp
        ))

        self._initial_state.remember(did, payload)
        for handler in self.updates[did]:
            handler(payload)

        if 'added_device' in payload:
            # {'did': 'lumi.fff', 'mac': 'fff', 'model': 'lumi.sen_ill.mgl01',
            # 'version': '21', 'zb_ver': '3.0'}
            device = payload['added_device']
            device['mac'] = '0x' + device['mac']
            device['type'] = 'zigbee'
            device['init'] = payload
            self.hass.create_task(self.async_setup_devices([device]))

    async def _handle_device_remove(self, payload: dict):
        """Remove device from Hass. """

        async def device_registry_updated(event: Event):
            if event.data['action'] != 'update':
                return

#            registry = self.hass.data['device_registry']
#            hass_device = registry.async_get(event.data['device_id'])
            # check empty identifiers
#            if not hass_device or not hass_device.identifiers:
#                return

#            domain, mac = next(iter(hass_device.identifiers))

            # remove from Hass
#            registry.async_remove_device(hass_device.id)

        self.hass.bus.async_listen(
            'device_registry_updated', device_registry_updated)

    def send(self, device: dict, data: dict):
        """ send command """
        try:
            payload = {}
            if device['type'] == 'zigbee' or 'paring' in data:
                did = data.get('did', device['did'])
                data.pop('did', '')
                params = []

                # convert hass prop to lumi prop
                if device['mi_spec']:
                    payload = {'cmd': 'write', 'did': did, 'id': 5}
                    for key, val in data.items():
                        if key == 'switch':
                            val = bool(val)
                        key = next(
                            p[0] for p in device['mi_spec'] if p[2] == key)
                        params.append({
                            'siid': int(key[0]), 'piid': int(key[2]), 'value': val
                        })

                    payload['mi_spec'] = params
                else:
                    params = [{
                        'res_name': next(
                            p[0] for p in device['params'] if p[2] == key),
                        'value': val
                    } for key, val in data.items()]

                    payload = {
                        'cmd': 'write',
                        'did': did,
                        'id': randint(0, 65535),
                        'params': params,
                    }

                payload = json.dumps(payload, separators=(',', ':')).encode()
                self._mqttc.publish('zigbee/recv', payload)
            elif device['type'] == 'gateway':
                if ATTR_HS_COLOR in data:
                    hs_color = data.get(ATTR_HS_COLOR, 0)
                    brightness = (hs_color >> 24) & 0xFF
                    payload = {
                        'cmd': 'control',
                        'data': {
                            'blue': int((hs_color & 0xFF) * brightness / 100),
                            'breath': 500,
                            'green': int(
                                ((hs_color >> 8) & 0xFF) * brightness / 100),
                            'red': int(
                                ((hs_color >> 16) & 0xFF) * brightness / 100)},
                        'type': 'rgb',
                        'rev': 1,
                        'from': 'ha',
                        'id': randint(0, 65535)
                    }
                else:
                    payload = {
                        'cmd': 'control',
                        'data': data,
                        'rev': 1,
                        'from': 'ha',
                        'id': randint(0, 65535)
                    }
                payload = json.dumps(payload, separators=(',', ':')).encode()
                self._mqttc.publish('ioctl/recv', payload)
            return True
        except ConnectionError:
            return False


def prepare_aqaragateway(shell, model):
    """ Prepare supported Aqara Gateway """
    if model in SIGMASTAR_MODELS:
        command = "chattr -i /data/scripts"
        shell.run_command(command)
    if model in SIGMASTAR_MODELS:
        command = "asetprop persist.app.tty_enable true"
    else:
        command = "setprop persist.app.tty_enable true"
    shell.write(command.encode() + b"\n")
    if model in SIGMASTAR_MODELS:
        command = "asetprop persist.app.debug_log true"
    else:
        command = "setprop persist.app.debug_log true"
    shell.write(command.encode() + b"\n")
    command = "mkdir -p /data/scripts"
    shell.write(command.encode() + b"\n")
    command = "echo -e '#!/bin/sh\r\n\r\nfw_manager.sh -r\r\n" \
        "fw_manager.sh -t -k' > /data/scripts/post_init.sh"
    shell.run_command(command)
    command = "chmod a+x /data/scripts/post_init.sh"
    shell.run_command(command)
    command = "mkdir -p /data/bin"
    shell.write(command.encode() + b"\n")
    if model in ('lumi.camera.agl001'):
        shell.check_bin('mosquitto', MD5_MOSQUITTO_G2HPRO_ARMV7L , 'bin/armv7l/mosquitto_g2hpro')
        command = "chattr +i /data/scripts"
        shell.run_command(command)
    elif model in SIGMASTAR_MODELS:
        shell.check_bin('mosquitto', MD5_MOSQUITTO_NEW_ARMV7L , 'bin/armv7l/mosquitto_new')
        command = "chattr +i /data/scripts"
        shell.run_command(command)
    elif model in REALTEK_MODELS:
        shell.check_bin('mosquitto', MD5_MOSQUITTO_MIPSEL, 'bin/mipsel/mosquitto')


def is_aqaragateway(host: str,
                    password: str,
                    device_name: str,
                    patched_fw: bool) -> Optional[dict]:
    """return name if is supported gateway"""
    result = {}
    result['status'] = 'error'
    token = None
    device_name = device_name.lower()

    if host:
        try:
            socket.inet_aton(host)
            if device_name and 'g2h' in device_name:
                shell = TelnetShellG2H(host, password)
                shell.login()
                raw = str(shell.read_file('/etc/build.prop'))
                data = re.search(r"ro\.sys\.name=([a-zA-Z0-9.-]+).+", raw)
                name = data.group(1) if data else ''
                data = re.search(r"ro\.sys\.model=([a-zA-Z0-9.-]+).+", raw)
                model = data.group(1) if data else ''
                raw = str(shell.read_file('/mnt/config/miio/device.conf'))
                data = re.search(r"mac=([a-zA-Z0-9:]+).+", raw)
                mac = data.group(1) if data else ''
            elif device_name:
                if "e1" in device_name:
                    shell = TelnetShellE1(host, password)
                elif (('g2h pro' in device_name) or ("g3" in device_name) or
                      ("g5 pro" in device_name) or ("m100" in device_name) or
                      ("m200" in device_name) or ("g410" in device_name)):
                    shell = TelnetShellG3(host, password)
                elif (("m2 2022" in device_name) or ("m1s 2022" in device_name) or
                        ("m3" in device_name) or ("m1s gen2" in device_name) or
                        ("v1" in device_name)):
                    shell = TelnetShellM2POE(host, password)
                else:
                    shell = TelnetShell(host, password)
                shell.login()
                prop_raw = shell.get_prop("")
                if 'g2h pro' in device_name:
                    data = re.search(r"\[ro\.sys\.model\]: \[([a-zA-Z0-9.-]+)\]", prop_raw)
                    model = data.group(1) if data else shell.get_prop("ro.sys.model")
                else:
                    data = re.search(r"\[persist\.sys\.model\]: \[([a-zA-Z0-9.-]+)\]", prop_raw)
                    model = data.group(1) if data else shell.get_prop("persist.sys.model")
                data = re.search(r"\[ro\.sys\.name\]: \[([a-zA-Z0-9.-]+)\]", prop_raw)
                name = data.group(1) if data else shell.get_prop("ro.sys.name")
                data = re.search(r"\[persist\.sys\.miio_mac\]: \[([a-zA-Z0-9.-]+)\]", prop_raw)
                mac = data.group(1) if data else shell.get_prop("persist.sys.miio_mac")
                token = shell.get_token()
            else:
                return result

        except (ConnectionError, EOFError, socket.error):
            result['status'] = "connection_error"
            return result

        if model in DEVICES[0]:
            result[CONF_NAME] = "{}-{}".format(
                name, mac[-5:].upper().replace(":", ""))
            result['model'] = model
            result['status'] = 'ok'
            result['token'] = token
            if model in SUPPORTED_MODELS and not patched_fw:
                prepare_aqaragateway(shell, model)
        if shell:
            shell.close()

    return result
