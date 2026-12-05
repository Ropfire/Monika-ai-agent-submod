"""Live, loopback-only telemetry probe using the real backend lifespan.

Run: backend/.venv/Scripts/python.exe tools/live_telemetry.py
No screenshots or LLM requests. Data lives under backend/data/live_telemetry/.
"""
import os
import sys
from pathlib import Path
from contextlib import asynccontextmanager

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
DATA = ROOT / "backend" / "data" / "live_telemetry"
os.environ["MONIKA_MEMORY_DB"] = str(DATA / "telemetry.db")
os.environ["MONIKA_DIARY_DIR"] = str(DATA / "diary")
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"

from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import HTMLResponse
import backend.main as backend
from backend.memory.models import CoreMemoryBlock


@asynccontextmanager
async def lifespan(app):
    # Seed only this diagnostic DB so backend startup does not import personal
    # MAS memories. Sampling uses the same service, store and shutdown as MAS.
    await backend.memory_store.initialize()
    core = await backend.memory_store.get_core_memory()
    if not core.key_relationship_facts:
        core = CoreMemoryBlock(player_name="Диагностика", affection_level=1000,
                               key_relationship_facts=["Изолированный тест телеметрии"])
        await backend.memory_store.update_core_memory(core)
    backend.config.perception.enabled = True
    backend.config.perception.allow_screenshots = False
    backend.config.perception.heartbeat_seconds = 5
    # Explicit single-machine diagnostic only; production defaults to client.
    backend.config.perception.source_mode = "server"
    async with backend.lifespan(app):
        yield


app = FastAPI(lifespan=lifespan)


@app.middleware("http")
async def local_only(request: Request, call_next):
    if request.client and request.client.host not in ("127.0.0.1", "::1", "testclient"):
        raise HTTPException(403, "Loopback only")
    return await call_next(request)


@app.get("/snapshot")
async def snapshot():
    service = backend.perception_service
    return {
        "running": service is not None,
        "screenshots": False,
        "heartbeat_seconds": 5,
        "latest": service.latest() if service else {},
        "prompt": service.prompt_block() if service else "",
        "history": await backend.memory_store.get_recent_perception(limit=12),
    }


@app.get("/", response_class=HTMLResponse)
async def page():
    return '''<!doctype html><html lang="ru"><meta charset="utf-8">
<title>Проверка телеметрии Моники</title>
<style>body{font:16px system-ui;background:#16151c;color:#eee;margin:32px;max-width:1100px}
h1{color:#f1a9c4}pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#23212d;padding:20px;border-radius:10px}
small{color:#bbb}button{padding:10px;cursor:pointer}#state{color:#a5e5b0}</style>
<h1>Телеметрия Моники — живая проверка</h1>
<p>Переключите окно, поработайте несколько секунд, затем вернитесь сюда.
Опрос каждые 5 секунд. Страница обновляется раз в секунду.</p>
<p><strong>Без скриншотов, без LLM, без рабочей базы.</strong>
Записываются заголовки окон и системные показатели; не открывайте приватные окна во время теста.</p>
<p id="state">Подключение…</p><button id="pause">Заморозить экран</button>
<small> Кнопка останавливает обновление страницы, не сборщик.</small>
<h2>Последний сэмпл</h2><pre id="latest"></pre>
<h2>Что увидит Моника в промпте</h2><pre id="prompt"></pre>
<h2>Последние сохранённые сэмплы</h2>
<p><small>В историю пишется смена процесса/медиа или истечение интервала политики.
Последний сэмпл обновляется чаще; история — не журнал каждой секунды.</small></p><pre id="history"></pre>
<script>
let paused=false;
document.getElementById('pause').onclick=()=>{paused=!paused;document.getElementById('pause').textContent=paused?'Продолжить':'Заморозить экран';};
async function tick(){if(paused)return;try{const r=await fetch('/snapshot',{cache:'no-store'});if(!r.ok)throw Error(r.status);
const d=await r.json();document.getElementById('state').textContent='Сборщик '+(d.running?'работает':'остановлен')+' · '+new Date().toLocaleTimeString();
for(const k of ['latest','history'])document.getElementById(k).textContent=JSON.stringify(d[k],null,2);
document.getElementById('prompt').textContent=d.prompt;
}catch(e){document.getElementById('state').textContent='Нет связи: '+e;}}
setInterval(tick,1000);tick();
</script></html>'''


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=23335, log_level="info")
