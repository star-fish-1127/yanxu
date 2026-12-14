import secrets
import time
from pathlib import Path

import json

from fastapi import FastAPI
from fastapi.responses import JSONResponse

from .services.jsonutil import json_default


class YanxuJSONResponse(JSONResponse):
    def render(self, content) -> bytes:
        return json.dumps(content, ensure_ascii=False, allow_nan=False, separators=(",", ":"), default=json_default).encode("utf-8")
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .auth import LocalAuthMiddleware, signature
from .config import APP_ROOT, get_settings
from .api import agents, calculations, finance, jobs, securities, simulations, snapshots, versions

app = FastAPI(title="研序 API", version="1.0.0", docs_url="/docs", openapi_url="/openapi.json", default_response_class=YanxuJSONResponse)
settings = get_settings()
app.add_middleware(LocalAuthMiddleware)
app.add_middleware(CORSMiddleware, allow_origins=settings.origins, allow_credentials=True, allow_methods=["*"], allow_headers=["Content-Type", "Idempotency-Key", "X-CSRF-Token"])

for router in (securities.router, jobs.router, agents.router, versions.router, simulations.router, snapshots.router, calculations.router, finance.router):
    app.include_router(router, prefix="/api/v1", default_response_class=YanxuJSONResponse)

from fastapi.routing import APIRoute
for route in app.routes:
    if isinstance(route, APIRoute):
        route.default_response_class = YanxuJSONResponse


@app.get("/api/v1/health")
def health():
    return {"status": "ok", "service": "yanxu-api", "version": "1.0.0"}


@app.post("/api/v1/auth/session")
def session():
    expiry = str(int(time.time()) + 7 * 24 * 3600)
    csrf = secrets.token_urlsafe(32)
    from fastapi import Response
    response = Response(content='{"user":"local-user","authenticated":true}', media_type="application/json")
    response.set_cookie("yanxu_session", f"{expiry}.{signature(expiry)}", httponly=True, secure=False, samesite="strict", max_age=7 * 24 * 3600, path="/")
    response.set_cookie("yanxu_csrf", csrf, httponly=False, secure=False, samesite="strict", max_age=7 * 24 * 3600, path="/")
    response.headers["X-CSRF-Token"] = csrf
    return response


dist = APP_ROOT / "frontend/dist"
if dist.is_dir():
    app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    def spa(full_path: str):
        requested = (dist / full_path).resolve()
        try:
            requested.relative_to(dist.resolve())
        except ValueError:
            return FileResponse(dist / "index.html")
        return FileResponse(requested if requested.is_file() else dist / "index.html")
