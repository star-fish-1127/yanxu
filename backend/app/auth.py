import hashlib
import hmac
import time

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from .config import get_settings


def signature(payload: str) -> str:
    secret = get_settings().session_secret.encode()
    return hmac.new(secret, payload.encode(), hashlib.sha256).hexdigest()


def valid_session(value: str | None) -> bool:
    if not value or "." not in value:
        return False
    expiry, supplied = value.rsplit(".", 1)
    return expiry.isdigit() and int(expiry) >= int(time.time()) and hmac.compare_digest(signature(expiry), supplied)


class LocalAuthMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        if path in {"/api/v1/auth/session", "/api/v1/health", "/openapi.json", "/docs", "/docs/oauth2-redirect"} or not path.startswith("/api/"):
            return await call_next(request)
        if not valid_session(request.cookies.get("yanxu_session")):
            return JSONResponse(status_code=401, content={"detail": {"code": "session_required", "message": "请先建立本地会话", "retryable": False}})
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            fetch_site = request.headers.get("sec-fetch-site")
            origin = request.headers.get("origin")
            allowed = set(get_settings().origins)
            if fetch_site == "cross-site" or (origin and origin not in allowed and origin != str(request.base_url).rstrip("/")):
                return JSONResponse(status_code=403, content={"detail": {"code": "cross_site_rejected", "message": "拒绝跨站本机操作", "retryable": False}})
            token = request.headers.get("x-csrf-token")
            cookie = request.cookies.get("yanxu_csrf")
            if not token or not cookie or not hmac.compare_digest(token, cookie):
                return JSONResponse(status_code=403, content={"detail": {"code": "csrf_rejected", "message": "CSRF 校验失败", "retryable": False}})
        return await call_next(request)
