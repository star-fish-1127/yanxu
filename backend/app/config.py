from functools import lru_cache
import os
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

APP_ROOT = Path(__file__).resolve().parents[2]
APP_PORT = os.getenv("YANXU_PORT", "30170")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=APP_ROOT / ".env", env_prefix="YANXU_", extra="ignore")

    database_url: str = "postgresql+psycopg://zhaoxiang@127.0.0.1:5432/yanxu"
    investment_root: Path = APP_ROOT.parent
    var_dir: Path = APP_ROOT / "var"
    doubao_executable: Path = APP_ROOT / "tools/node_modules/.bin/doubao"
    agent_home: Path | None = None
    agent_timeout_seconds: int = 180
    environment: str = "development"
    session_secret: str = "local-development-secret-change-me"
    allowed_origins: str = (
        "http://127.0.0.1:5173,http://localhost:5173,"
        f"http://127.0.0.1:{APP_PORT},http://localhost:{APP_PORT}"
    )

    def model_post_init(self, _context) -> None:
        if not self.var_dir.is_absolute():
            self.var_dir = (APP_ROOT / self.var_dir).resolve()
        if not self.doubao_executable.is_absolute():
            self.doubao_executable = (APP_ROOT / self.doubao_executable).resolve()
        self.investment_root = self.investment_root.resolve()
        self.agent_home = (self.agent_home or self.var_dir / "agent-home").resolve()

    @property
    def origins(self) -> list[str]:
        return [item.strip() for item in self.allowed_origins.split(",") if item.strip()]


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    for child in ("jobs", "versions", "imports", "backups", "logs"):
        (settings.var_dir / child).mkdir(parents=True, exist_ok=True)
    return settings
