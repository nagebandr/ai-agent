"""List devices and switch lights through the Yandex Smart Home API."""

import json
import os
import re
from contextlib import closing
from http.client import HTTPException, HTTPSConnection

TOKEN_ENV = "AI_AGENT_YANDEX_HOME_TOKEN"
API_HOST = "api.iot.yandex.net"
ON_OFF = "devices.capabilities.on_off"
PAGE_SIZE = 8
MAX_RESPONSE_BYTES = 2_000_000


def _request(path, payload=None):
    token = os.environ.get(TOKEN_ENV, "").strip()
    if not token:
        raise ValueError(
            f"Нужен OAuth-токен Яндекса. Задайте {TOKEN_ENV} скрытым вводом в терминале "
            "запуска агента. Не вставляйте токен в чат."
        )
    if not token.isascii() or not token.isprintable() or any(char.isspace() for char in token):
        raise ValueError("Некорректный формат OAuth-токена Яндекса.")

    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    method = "GET"
    body = None
    if payload is not None:
        method = "POST"
        body = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    try:
        with closing(HTTPSConnection(API_HOST, timeout=10)) as connection:
            connection.request(method, path, body=body, headers=headers)
            with connection.getresponse() as response:
                if response.status in (401, 403):
                    scope = "iot:view" if payload is None else "iot:control"
                    raise ValueError(
                        f"Яндекс отклонил запрос (HTTP {response.status}). "
                        f"Проверьте срок действия токена и разрешение {scope}."
                    )
                if response.status != 200:
                    raise ValueError(f"API умного дома Яндекса вернул HTTP {response.status}.")
                raw = response.read(MAX_RESPONSE_BYTES + 1)
    except (OSError, HTTPException):
        raise ValueError("Не удалось получить ответ от API умного дома Яндекса.") from None
    if len(raw) > MAX_RESPONSE_BYTES:
        raise ValueError("Ответ API умного дома Яндекса слишком большой.")
    try:
        data = json.loads(raw)
    except (ValueError, UnicodeError):
        raise ValueError("API умного дома Яндекса вернул некорректный JSON.") from None
    if not isinstance(data, dict) or data.get("status") != "ok":
        raise ValueError("API умного дома Яндекса не подтвердил запрос.")
    return data


def _devices(data):
    devices = data.get("devices")
    if not isinstance(devices, list) or not all(isinstance(device, dict) for device in devices):
        raise ValueError("API умного дома Яндекса вернул некорректный список устройств.")
    return devices


def _is_switchable_light(device):
    kind = device.get("type")
    return (
        isinstance(kind, str)
        and (kind == "devices.types.light" or kind.startswith("devices.types.light."))
        and any(capability.get("type") == ON_OFF for capability in device.get("capabilities", []))
    )


def list_devices(offset=0):
    if type(offset) is not int or offset < 0:
        raise ValueError("Смещение должно быть целым числом от 0.")
    data = _request("/v1.0/user/info")
    devices = _devices(data)
    rooms = {room["id"]: room.get("name") for room in data.get("rooms", [])}
    end = offset + PAGE_SIZE
    return {
        "items": [{
            "id": device["id"],
            "name": device["name"],
            "type": device["type"],
            "room": rooms.get(device.get("room")),
            "can_switch": _is_switchable_light(device),
        } for device in devices[offset:end]],
        "next_offset": end if end < len(devices) else None,
    }


def set_light(device_id, enabled):
    if not isinstance(device_id, str) or not device_id.strip() or type(enabled) is not bool:
        raise ValueError("Нужны ID лампы из списка устройств и состояние on/off.")
    devices = _devices(_request("/v1.0/user/info"))
    lamp = next((device for device in devices if device.get("id") == device_id), None)
    if lamp is None or not _is_switchable_light(lamp):
        raise ValueError("Указанное устройство не является доступной лампой с включением и выключением.")
    result = _request("/v1.0/devices/actions", {"devices": [{
        "id": device_id,
        "actions": [{"type": ON_OFF, "state": {"instance": "on", "value": enabled}}],
    }]})
    for device in _devices(result):
        if device.get("id") != device_id:
            continue
        for capability in device.get("capabilities", []):
            state = capability.get("state", {})
            if capability.get("type") == ON_OFF and state.get("instance") == "on":
                action = state.get("action_result", {})
                if action.get("status") == "DONE":
                    return {"id": device_id, "name": lamp["name"], "enabled": enabled}
                code = action.get("error_code")
                if isinstance(code, str) and re.fullmatch(r"[A-Z0-9_]{1,80}", code):
                    raise ValueError(f"Яндекс не выполнил команду для лампы. Код ошибки: {code}.")
    raise ValueError("Яндекс не подтвердил выполнение команды для лампы.")
