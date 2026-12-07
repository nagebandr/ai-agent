import os
import unittest
from pathlib import Path
from unittest.mock import patch

from ai_agent.tools import yandex_home
from ai_agent.core.instructions import Instructions
from ai_agent.tools.native import NativeTools


class YandexHomeTests(unittest.TestCase):
    def test_missing_token_requests_terminal_setup(self):
        with patch.dict(os.environ, {yandex_home.TOKEN_ENV: ""}):
            with self.assertRaisesRegex(ValueError, "Не вставляйте токен в чат"):
                yandex_home.list_devices()

    def test_native_lists_devices_and_switches_only_a_light(self):
        lamp = {
            "id": "lamp",
            "name": "Лампа",
            "type": "devices.types.light",
            "room": "room",
            "capabilities": [{"type": yandex_home.ON_OFF}],
        }
        socket = {**lamp, "id": "socket", "type": "devices.types.socket"}
        inventory = {"devices": [lamp, socket], "rooms": [{"id": "room", "name": "Спальня"}]}
        done = {"devices": [{"id": "lamp", "capabilities": [{
            "type": yandex_home.ON_OFF,
            "state": {"instance": "on", "action_result": {"status": "DONE"}},
        }]}]}
        root = Path(__file__).resolve().parents[1]
        native = NativeTools(Instructions(root, None), root, None, "sh")
        tools = {item["function"]["name"] for item in native.definitions()}
        self.assertTrue({"yandex_home_devices", "yandex_home_set_light"} <= tools)

        with patch.object(yandex_home, "_request", side_effect=[inventory, inventory, inventory, done]) as request:
            devices = native.call("yandex_home_devices", {})["items"]
            self.assertEqual(devices[0]["room"], "Спальня")
            self.assertFalse(devices[1]["can_switch"])
            with self.assertRaisesRegex(ValueError, "не является доступной лампой"):
                native.call("yandex_home_set_light", {"device_id": "socket", "enabled": True})
            self.assertEqual(request.call_count, 2)
            self.assertEqual(native.call("yandex_home_set_light", {"device_id": "lamp", "enabled": False}), {
                "id": "lamp", "name": "Лампа", "enabled": False,
            })
            request.assert_called_with("/v1.0/devices/actions", {"devices": [{
                "id": "lamp",
                "actions": [{"type": yandex_home.ON_OFF, "state": {"instance": "on", "value": False}}],
            }]})
