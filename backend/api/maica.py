"""MAICA submod compatibility HTTP endpoints and WebSocket chat protocol."""
import asyncio
import json
import logging
import re
import time
from typing import Any, Dict, Optional

import httpx
from fastapi import APIRouter, Request, WebSocket, WebSocketDisconnect

from backend.api.deps import AppRuntime, api_credentials_valid

logger = logging.getLogger("monika.server")

# Встроенный оффлайн-словарь координат для мгновенного и надежного распознавания городов
OFFLINE_CITIES_COORDINATES = {
    "сургут": {"latitude": 61.25757, "longitude": 73.41775, "name": "Сургут", "country": "Россия", "timezone": "Asia/Yekaterinburg"},
    "москва": {"latitude": 55.7558, "longitude": 37.6173, "name": "Москва", "country": "Россия", "timezone": "Europe/Moscow"},
    "санкт-петербург": {"latitude": 59.9343, "longitude": 30.3351, "name": "Санкт-Петербург", "country": "Россия", "timezone": "Europe/Moscow"},
    "питер": {"latitude": 59.9343, "longitude": 30.3351, "name": "Санкт-Петербург", "country": "Россия", "timezone": "Europe/Moscow"},
    "спб": {"latitude": 59.9343, "longitude": 30.3351, "name": "Санкт-Петербург", "country": "Россия", "timezone": "Europe/Moscow"},
    "новосибирск": {"latitude": 55.0084, "longitude": 82.9357, "name": "Новосибирск", "country": "Россия", "timezone": "Asia/Novosibirsk"},
    "екатеринбург": {"latitude": 56.8389, "longitude": 60.6057, "name": "Екатеринбург", "country": "Россия", "timezone": "Asia/Yekaterinburg"},
    "казань": {"latitude": 55.7887, "longitude": 49.1221, "name": "Казань", "country": "Россия", "timezone": "Europe/Moscow"},
    "нижний новгород": {"latitude": 56.2965, "longitude": 43.9361, "name": "Нижний Новгород", "country": "Россия", "timezone": "Europe/Moscow"},
    "челябинск": {"latitude": 55.1644, "longitude": 61.4368, "name": "Челябинск", "country": "Россия", "timezone": "Asia/Yekaterinburg"},
    "самара": {"latitude": 53.2415, "longitude": 50.2212, "name": "Самара", "country": "Россия", "timezone": "Europe/Samara"},
    "омск": {"latitude": 54.9885, "longitude": 73.3242, "name": "Омск", "country": "Россия", "timezone": "Asia/Omsk"},
    "ростов-на-дону": {"latitude": 47.2357, "longitude": 39.7015, "name": "Ростов-на-Дону", "country": "Россия", "timezone": "Europe/Moscow"},
    "ростов": {"latitude": 47.2357, "longitude": 39.7015, "name": "Ростов-на-Дону", "country": "Россия", "timezone": "Europe/Moscow"},
    "уфа": {"latitude": 54.7388, "longitude": 55.9721, "name": "Уфа", "country": "Россия", "timezone": "Asia/Yekaterinburg"},
    "красноярск": {"latitude": 56.0153, "longitude": 92.8932, "name": "Красноярск", "country": "Россия", "timezone": "Asia/Krasnoyarsk"},
    "воронеж": {"latitude": 51.6720, "longitude": 39.1843, "name": "Воронеж", "country": "Россия", "timezone": "Europe/Moscow"},
    "пермь": {"latitude": 58.0105, "longitude": 56.2502, "name": "Пермь", "country": "Россия", "timezone": "Asia/Yekaterinburg"},
    "волгоград": {"latitude": 48.7080, "longitude": 44.5133, "name": "Волгоград", "country": "Россия", "timezone": "Europe/Volgograd"},
    "краснодар": {"latitude": 45.0393, "longitude": 38.9872, "name": "Краснодар", "country": "Россия", "timezone": "Europe/Moscow"},
    "тюмень": {"latitude": 57.1522, "longitude": 65.5272, "name": "Тюмень", "country": "Россия", "timezone": "Asia/Yekaterinburg"},
    "нижневартовск": {"latitude": 60.9397, "longitude": 76.5597, "name": "Нижневартовск", "country": "Россия", "timezone": "Asia/Yekaterinburg"},
    "ханты-мансийск": {"latitude": 61.0042, "longitude": 69.0019, "name": "Ханты-Мансийск", "country": "Россия", "timezone": "Asia/Yekaterinburg"},
    "нефтеюганск": {"latitude": 61.0998, "longitude": 72.6030, "name": "Нефтеюганск", "country": "Россия", "timezone": "Asia/Yekaterinburg"},
    "саратов": {"latitude": 51.5406, "longitude": 46.0086, "name": "Саратов", "country": "Россия", "timezone": "Europe/Saratov"},
    "тольятти": {"latitude": 53.5303, "longitude": 49.3461, "name": "Тольятти", "country": "Россия", "timezone": "Europe/Samara"},
    "ижевск": {"latitude": 56.8528, "longitude": 53.2045, "name": "Ижевск", "country": "Россия", "timezone": "Europe/Samara"},
    "барнаул": {"latitude": 53.3606, "longitude": 83.7636, "name": "Барнаул", "country": "Россия", "timezone": "Asia/Barnaul"},
    "иркутск": {"latitude": 52.2870, "longitude": 104.2810, "name": "Иркутск", "country": "Россия", "timezone": "Asia/Irkutsk"},
    "хабаровск": {"latitude": 48.4827, "longitude": 135.0840, "name": "Хабаровск", "country": "Россия", "timezone": "Asia/Vladivostok"},
    "владивосток": {"latitude": 43.1198, "longitude": 131.8869, "name": "Владивосток", "country": "Россия", "timezone": "Asia/Vladivostok"},
    "сочи": {"latitude": 43.6028, "longitude": 39.7342, "name": "Сочи", "country": "Россия", "timezone": "Europe/Moscow"},
    "калининград": {"latitude": 54.7104, "longitude": 20.4522, "name": "Калининград", "country": "Россия", "timezone": "Europe/Kaliningrad"},
    "минск": {"latitude": 53.9006, "longitude": 27.5590, "name": "Минск", "country": "Беларусь", "timezone": "Europe/Minsk"},
    "астана": {"latitude": 51.1694, "longitude": 71.4491, "name": "Астана", "country": "Казахстан", "timezone": "Asia/Almaty"},
    "алматы": {"latitude": 43.2220, "longitude": 76.8512, "name": "Алматы", "country": "Казахстан", "timezone": "Asia/Almaty"},
    "токио": {"latitude": 35.6762, "longitude": 139.6503, "name": "Токио", "country": "Япония", "timezone": "Asia/Tokyo"},
    "tokyo": {"latitude": 35.6762, "longitude": 139.6503, "name": "Tokyo", "country": "Japan", "timezone": "Asia/Tokyo"},
    "лондон": {"latitude": 51.5074, "longitude": -0.1278, "name": "Лондон", "country": "Великобритания", "timezone": "Europe/London"},
    "london": {"latitude": 51.5074, "longitude": -0.1278, "name": "London", "country": "United Kingdom", "timezone": "Europe/London"},
    "нью-йорк": {"latitude": 40.7128, "longitude": -74.0060, "name": "Нью-Йорк", "country": "США", "timezone": "America/New_York"},
    "new york": {"latitude": 40.7128, "longitude": -74.0060, "name": "New York", "country": "United States", "timezone": "America/New_York"},
}


async def geocode_location(location_name: str) -> Optional[Dict[str, Any]]:
    """
    Разрешает текстовое название города в координаты (широту и долготу).
    1. Проверяет встроенный быстрый оффлайн-словарь.
    2. Запрашивает открытый геокодер Open-Meteo.
    3. При необходимости запрашивает OpenStreetMap (Nominatim).
    """
    if not location_name or not str(location_name).strip():
        return None

    if isinstance(location_name, bytes):
        try:
            clean = location_name.decode("utf-8")
        except UnicodeDecodeError:
            try:
                clean = location_name.decode("cp1251")
            except Exception:
                clean = location_name.decode("latin1", "replace")
    else:
        clean = str(location_name).strip()
        try:
            if any("\u00c0" <= ch <= "\u00ff" for ch in clean):
                clean = clean.encode("latin1").decode("cp1251")
        except Exception:
            pass

    normalized = re.sub(r"^(г\.|город|city)\s+", "", clean, flags=re.IGNORECASE).strip()
    key = normalized.lower()

    if key in OFFLINE_CITIES_COORDINATES:
        return OFFLINE_CITIES_COORDINATES[key].copy()

    try:
        async with httpx.AsyncClient(timeout=4.0) as client:
            resp = await client.get(
                "https://geocoding-api.open-meteo.com/v1/search",
                params={"name": normalized, "count": 1, "language": "ru", "format": "json"},
            )
            if resp.status_code == 200:
                data = resp.json()
                results = data.get("results")
                if results:
                    r0 = results[0]
                    return {
                        "latitude": float(r0["latitude"]),
                        "longitude": float(r0["longitude"]),
                        "name": r0.get("name") or normalized,
                        "country": r0.get("country", ""),
                        "timezone": r0.get("timezone", "UTC"),
                    }
    except Exception as e:
        logger.warning("Open-Meteo geocoding error for '%s': %s", normalized, e)

    try:
        async with httpx.AsyncClient(timeout=4.0) as client:
            resp = await client.get(
                "https://nominatim.openstreetmap.org/search",
                params={"q": normalized, "format": "json", "limit": 1},
                headers={"User-Agent": "MonikaAIAgent/1.0"},
            )
            if resp.status_code == 200:
                results = resp.json()
                if results:
                    r0 = results[0]
                    return {
                        "latitude": float(r0["lat"]),
                        "longitude": float(r0["lon"]),
                        "name": r0.get("display_name", normalized).split(",")[0],
                        "country": "",
                        "timezone": "UTC",
                    }
    except Exception as e:
        logger.warning("Nominatim geocoding error for '%s': %s", normalized, e)

    return None


def maica_router(deps: AppRuntime) -> APIRouter:
    router = APIRouter()

    @router.get("/legality")
    @router.get("/check_legality")
    @router.post("/legality")
    @router.post("/check_legality")
    async def check_legality(
        request: Request,
        access_token: Optional[str] = None,
        content: Optional[str] = None,
    ):
        """
        Обработчик проверки токена и геолокации для сабмода MAICA.
        """
        req_content = content or request.query_params.get("content")
        if not req_content and request.method == "POST":
            try:
                body = await request.json()
                if isinstance(body, dict):
                    req_content = body.get("content")
            except Exception:
                pass

        if not req_content:
            return {"success": True, "status": "ok", "legal": True, "auth": True, "content": "Player"}

        try:
            if isinstance(req_content, (str, bytes)):
                content_data = json.loads(req_content)
            else:
                content_data = req_content
        except Exception as e:
            logger.warning("Legality content json decode error: %s", e)
            content_data = {"object": "geolocation", "value": str(req_content)}

        verification_object = content_data.get("object")
        verification_value = content_data.get("value")

        if verification_object == "geolocation" and verification_value:
            geo = await geocode_location(str(verification_value))
            if geo:
                logger.info(
                    "Geolocation resolved for '%s': %s, %s (%s)",
                    verification_value,
                    geo["latitude"],
                    geo["longitude"],
                    geo["name"],
                )
                try:
                    core = await deps.memory_store.get_core_memory()
                    place_repr = f"{geo['name']}, {geo['country']}".strip(", ")
                    core.active_player_preferences["geolocation"] = place_repr
                    core.active_player_preferences["latitude"] = str(geo["latitude"])
                    core.active_player_preferences["longitude"] = str(geo["longitude"])
                    await deps.memory_store.update_core_memory(core)
                except Exception as e:
                    logger.warning("Failed to update core memory with geolocation: %s", e)

                return {
                    "success": True,
                    "status": "ok",
                    "legal": True,
                    "auth": True,
                    "content": geo,
                }
            logger.warning("Geolocation NOT found for '%s'", verification_value)
            return {
                "success": False,
                "status": "error",
                "legal": False,
                "auth": True,
                "exception": f"Не удалось найти место: {verification_value}",
                "content": None,
            }

        return {"success": True, "status": "ok", "legal": True, "auth": True, "content": "Verified"}

    @router.get("/defaults")
    @router.get("/get_defaults")
    async def get_defaults():
        llm = deps.llm_client
        active_model = llm.active_model()
        content = {
            "default_model": active_model,
            "provider": llm.default_provider,
            "temperature": 0.7,
            "max_tokens": 1200,
        }
        return {
            "success": True,
            "default_model": active_model,
            "provider": llm.default_provider,
            "temperature": 0.7,
            "max_tokens": 1200,
            "content": content,
        }

    @router.get("/workload")
    @router.get("/get_workload")
    async def get_workload():
        return {
            "success": True,
            "workload": "idle",
            "queue_size": 0,
            "active_sessions": 1,
            "content": {
                "onliners": 1,
                "local": {
                    "gpu0": {
                        "mean_utilization": 15,
                        "vram": "12288 MiB",
                        "mean_memory": 2048,
                        "mean_consumption": 45,
                        "tflops": 100,
                    }
                },
            },
        }

    @router.get("/version")
    async def get_version():
        return {"success": True, "version": "1.8.20", "backend": "monika-agent-backend"}

    @router.get("/accessibility")
    @router.post("/accessibility")
    async def accessibility():
        return {
            "success": True,
            "accessible": True,
            "service": "monika-agent-backend",
            "content": "serving",
        }

    @router.post("/register")
    async def register_endpoint():
        return {"success": True, "content": "monika-local-token-authorized"}

    @router.post("/savefile")
    async def savefile_endpoint(request: Request):
        try:
            body = await request.json()
            if isinstance(body, dict):
                core = await deps.memory_store.get_core_memory()
                updated = False
                if body.get("mas_playername"):
                    core.player_name = str(body["mas_playername"])
                    updated = True
                if body.get("mas_affection") is not None:
                    try:
                        core.affection_level = float(body["mas_affection"])
                        updated = True
                    except (ValueError, TypeError):
                        pass
                if body.get("mas_geolocation"):
                    core.active_player_preferences["geolocation"] = str(body["mas_geolocation"])
                    updated = True
                if updated:
                    await deps.memory_store.update_core_memory(core)
                    logger.info(
                        "CoreMemory updated from savefile: player=%s, aff=%s, loc=%s",
                        core.player_name,
                        core.affection_level,
                        core.active_player_preferences.get("geolocation"),
                    )
        except Exception as e:
            logger.warning("Savefile parse error: %s", e)
        return {"success": True}

    @router.get("/history")
    @router.post("/history")
    async def history_endpoint():
        return {"success": True, "content": []}

    @router.post("/trigger")
    @router.delete("/trigger")
    async def trigger_endpoint():
        return {"success": True}

    @router.websocket("/ws")
    @router.websocket("/websocket")
    async def websocket_chat_endpoint(ws: WebSocket):
        from backend.security.action_log import log_action

        if not api_credentials_valid(
            ws.headers.get("authorization"),
            ws.cookies.get("monika_api_token"),
            ws.query_params.get("token"),
        ):
            log_action("ws", "ws.auth.denied", status="denied", actor="unknown")
            await ws.close(code=1008)
            return
        await ws.accept()
        log_action("ws", "ws.connect", actor="client")
        logger.info("MAICA WebSocket client connected")
        await ws.send_text(json.dumps({
            "status": "maica_connection_initiated",
            "content": "Welcome to Monika AI Agent",
            "type": "init",
            "code": 200,
            "timestamp": int(time.time()),
        }))
        try:
            while True:
                data = await ws.receive_text()
                try:
                    msg = json.loads(data)
                except Exception:
                    continue

                msg_type = msg.get("type", "")
                if msg_type == "auth":
                    logger.info("WebSocket compatibility handshake received")
                    await ws.send_text(json.dumps({
                        "status": "maica_connection_established",
                        "content": "Authenticated",
                        "type": "auth",
                        "code": 200,
                        "timestamp": int(time.time()),
                    }))
                elif msg.get("reset") is True or "temperature" in msg or "max_tokens" in msg or msg_type == "setting":
                    logger.info("WebSocket client settings accepted")
                    await ws.send_text(json.dumps({
                        "status": "maica_params_accepted",
                        "content": "Settings accepted",
                        "type": "setting",
                        "code": 200,
                        "timestamp": int(time.time()),
                    }))
                elif msg_type in ("sping", "ping"):
                    await ws.send_text(json.dumps({
                        "status": "pong",
                        "content": "pong",
                        "type": "pong",
                        "code": 200,
                        "timestamp": int(time.time()),
                    }))
                elif msg_type in ("query", "proactive", "inspire") or "inspire" in msg:
                    query_text = msg.get("query", "")
                    is_proactive = (
                        not query_text
                        or msg_type in ("proactive", "inspire")
                        or "inspire" in msg
                        or msg.get("proactive") is True
                    )
                    try:
                        ws_player = msg.get("player_name")
                        ws_affection = msg.get("affection")
                        if is_proactive:
                            logger.info("WebSocket proactive thought requested")
                            log_action("ws", "ws.proactive", actor="client")
                            result = await deps.agent_loop.generate_proactive_thought(
                                player_name=ws_player,
                                affection=ws_affection,
                                location="spaceroom",
                            )
                        else:
                            logger.info("WebSocket query received: %s", query_text[:60])
                            log_action("ws", "ws.query", actor="player", details={"query_len": len(query_text)})
                            result = await deps.agent_loop.handle_message(
                                message=query_text,
                                player_name=ws_player,
                                affection=ws_affection,
                                location="spaceroom",
                            )
                        response_text = result.get("response", "")
                        expression = result.get("expression", "1eua")

                        segments = result.get("segments") or [
                            {"expression": expression, "text": response_text}
                        ]
                        for segment in segments:
                            text = segment.get("text", "")
                            if not text:
                                continue
                            code = segment.get("expression") or expression
                            full_chunk = f"[e:{code}] {text}\n\n"
                            await ws.send_text(json.dumps({
                                "status": "maica_core_streaming_continue",
                                "content": full_chunk,
                                "type": "chat",
                                "code": 200,
                                "timestamp": int(time.time()),
                            }))
                            await asyncio.sleep(0.05)

                        await ws.send_text(json.dumps({
                            "status": "maica_chat_loop_finished",
                            "content": "",
                            "type": "chat",
                            "code": 200,
                            "timestamp": int(time.time()),
                        }))
                    except Exception as e:
                        logger.exception("Error handling WebSocket query: %s", e)
                        await ws.send_text(json.dumps({
                            "status": "maica_core_streaming_continue",
                            "content": "[e:1eka] Прости, дорогой, возникла небольшая заминка с сетью... Но я рядом!",
                            "type": "chat",
                            "code": 200,
                            "timestamp": int(time.time()),
                        }))
                        await ws.send_text(json.dumps({
                            "status": "maica_chat_loop_finished",
                            "content": "",
                            "type": "chat",
                            "code": 200,
                            "timestamp": int(time.time()),
                        }))
        except WebSocketDisconnect:
            logger.info("MAICA WebSocket client disconnected")
        except Exception as e:
            logger.warning("MAICA WebSocket closed with exception: %s", e)

    return router
