"""Loopback smoke: real gaming-PC sender -> backend route, no production DB/LLM.
Creates no credentials on disk. Prints no titles or token.
"""
import asyncio
import os
import secrets
import sys
from pathlib import Path
from contextlib import asynccontextmanager

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import httpx
import uvicorn
from fastapi import FastAPI
from backend.perception.service import PerceptionService
from backend.perception.transport import telemetry_router
from tools.local_telemetry import collect, send_snapshot


async def check():
    token = secrets.token_urlsafe(32)
    previous = os.environ.get("MONIKA_TELEMETRY_TOKEN")
    os.environ["MONIKA_TELEMETRY_TOKEN"] = token
    service = PerceptionService(source_mode="client")
    app = FastAPI()
    app.include_router(telemetry_router(lambda: service))
    import socket
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(16)
        port = listener.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, log_level="error"))
        task = asyncio.create_task(server.serve(sockets=[listener]))
        try:
            for _ in range(100):
                if server.started:
                    break
                if task.done():
                    await task
                    raise RuntimeError("Receiver exited")
                await asyncio.sleep(0.02)
            if not server.started:
                raise RuntimeError("Receiver not ready")
            snapshot = await asyncio.to_thread(collect)
            result = await asyncio.to_thread(send_snapshot, "http://127.0.0.1:%d" % port, token, snapshot)
            assert result["accepted"]
            async with httpx.AsyncClient(trust_env=False) as client:
                response = await client.get("http://127.0.0.1:%d/api/perception/latest" % port,
                                            headers={"Authorization": "Bearer " + token})
                response.raise_for_status()
                data = response.json()
            assert data["latest"]["title"] == (snapshot.get("window") or {}).get("title")
            assert data["prompt"] and data["fresh"]
            print("PASS: real local sender -> HTTP -> cached gaming PC context")
            print("source=gaming_pc fresh=true screenshots=false LLM=false production_DB=false")
        finally:
            server.should_exit = True
            await task
            if previous is None:
                os.environ.pop("MONIKA_TELEMETRY_TOKEN", None)
            else:
                os.environ["MONIKA_TELEMETRY_TOKEN"] = previous


if __name__ == "__main__":
    asyncio.run(check())
