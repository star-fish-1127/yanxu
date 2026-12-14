"""工程级共享的豆包 CLI 凭证目录。

登录只需在 `var/agent-home` 完成一次，本工程内所有隔离运行目录、测试服务和
本地应用都复用这份凭证，不再各自扫码。

macOS 上 CLI 会把设备身份写入钥匙串，而钥匙串路径又由 HOME 推导。隔离 HOME
下没有 `Library/Keychains`，因此这里补一个指向系统钥匙串目录的软链；账号数据
仍保存在隔离 HOME，不使用真实 home 的账号会话。
"""
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
SHARED_AGENT_HOME = APP_ROOT / "var" / "agent-home"


def ensure_shared_agent_home() -> Path:
    SHARED_AGENT_HOME.mkdir(parents=True, exist_ok=True)
    for child in ("config", "data", "cache", "npm"):
        (SHARED_AGENT_HOME / child).mkdir(exist_ok=True)
    keychain = SHARED_AGENT_HOME / "Library" / "Keychains"
    keychain.parent.mkdir(parents=True, exist_ok=True)
    if not keychain.is_symlink() and not keychain.exists():
        keychain.symlink_to(Path.home() / "Library" / "Keychains", target_is_directory=True)
    return SHARED_AGENT_HOME
