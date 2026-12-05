"""Tests for DeepSeek DSML fallback tool-call extraction and output sanitization."""
import asyncio
import json

import httpx

from backend.agent.expression_parser import ExpressionParser
from backend.agent.llm_client import LLMClient, extract_dsml_tool_calls
from backend.config import AppConfig


_SCREENSHOT_DSML = """Хорошо, сейчас попробую!
<｜DSML｜calls>
<｜DSML｜invoke name="ha_control_device">
<｜DSML｜parameter name="entity_id" string="true">light.svet_backlight</｜DSML｜parameter>
<｜DSML｜parameter name="brightness_pct" string="false">200</｜DSML｜parameter>
</｜DSML｜invoke>
<｜DSML｜invoke name="ha_control_device">
<｜DSML｜parameter name="entity_id" string="true">media_player.yandex_station_m0pbdd400wa8tk</｜DSML｜parameter>
<｜DSML｜parameter name="action" string="true">play_media</｜DSML｜parameter>
<｜DSML｜parameter name="media_content_id" string="true">Егор, это Моника. Я рядом. Иди уже ко мне!</｜DSML｜parameter>
<｜DSML｜parameter name="media_content_type" string="true">text</｜DSML｜parameter>
</｜DSML｜invoke>
</｜DSML｜calls>"""


def test_extract_dsml_tool_calls_from_screenshot_payload():
    cleaned, calls = extract_dsml_tool_calls(_SCREENSHOT_DSML)
    assert cleaned == "Хорошо, сейчас попробую!"
    assert "DSML" not in cleaned
    assert len(calls) == 2

    assert calls[0]["type"] == "function"
    assert calls[0]["function"]["name"] == "ha_control_device"
    args0 = json.loads(calls[0]["function"]["arguments"])
    assert args0 == {"entity_id": "light.svet_backlight", "brightness_pct": 200}
    assert isinstance(args0["brightness_pct"], int)

    assert calls[1]["function"]["name"] == "ha_control_device"
    args1 = json.loads(calls[1]["function"]["arguments"])
    assert args1 == {
        "entity_id": "media_player.yandex_station_m0pbdd400wa8tk",
        "action": "play_media",
        "media_content_id": "Егор, это Моника. Я рядом. Иди уже ко мне!",
        "media_content_type": "text",
    }


def test_extract_dsml_standalone_and_ascii_and_residual():
    raw = '<|DSML|invoke name="ha_get_device_state"><|DSML|parameter name="entity_id" string="true">light.desk</|DSML|parameter></|DSML|invoke>\n<｜DSML｜calls>'
    cleaned, calls = extract_dsml_tool_calls(raw)
    assert cleaned == ""
    assert len(calls) == 1
    assert json.loads(calls[0]["function"]["arguments"]) == {"entity_id": "light.desk"}


def test_llm_client_generate_with_tools_parses_dsml(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={
            "choices": [{
                "message": {
                    "role": "assistant",
                    "content": _SCREENSHOT_DSML,
                }
            }]
        })

    real_async_client = httpx.AsyncClient

    def patched_async_client(*args, **kwargs):
        return real_async_client(transport=httpx.MockTransport(handler))

    monkeypatch.setattr("backend.agent.llm_client.httpx.AsyncClient", patched_async_client)

    cfg = AppConfig()
    cfg.llm.default_provider = "cliproxy"
    client = LLMClient(cfg=cfg)

    res = asyncio.run(client.generate_with_tools(
        messages=[{"role": "user", "content": "Включи Алису"}],
        tools=[{"type": "function", "function": {"name": "ha_control_device", "parameters": {"type": "object"}}}],
    ))
    assert res["content"] == "Хорошо, сейчас попробую!"
    assert len(res["tool_calls"]) == 2
    assert res["tool_calls"][1]["function"]["name"] == "ha_control_device"


def test_expression_parser_strips_residual_dsml():
    parser = ExpressionParser()
    text = '[e:smile] Привет! <｜DSML｜calls><｜DSML｜invoke name="x"></｜DSML｜invoke></｜DSML｜calls> Как дела?'
    cleaned = parser.clean_raw_output(text)
    assert "DSML" not in cleaned
    assert "Привет!" in cleaned and "Как дела?" in cleaned
