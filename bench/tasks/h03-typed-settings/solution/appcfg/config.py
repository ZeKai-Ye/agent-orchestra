from dataclasses import dataclass

TRUE = {"1", "true", "yes", "on"}
FALSE = {"0", "false", "no", "off"}
KNOWN = {"APP_HOST", "APP_PORT", "APP_WORKERS", "APP_DEBUG"}


@dataclass(frozen=True)
class Settings:
    host: str = "127.0.0.1"
    port: int = 8000
    workers: int = 2
    debug: bool = False


def _int(env, name, default, low, high=None):
    if name not in env:
        return default
    text = str(env[name]).strip()
    try:
        value = int(text)
    except ValueError:
        raise ValueError(f"{name} must be an integer, got {text!r}") from None
    if value < low or (high is not None and value > high):
        raise ValueError(f"{name} out of range: {value}")
    return value


def load(env) -> Settings:
    unknown = sorted(key for key in env if key.startswith("APP_") and key not in KNOWN)
    if unknown:
        raise ValueError(f"unknown setting(s): {', '.join(unknown)}")
    debug = False
    if "APP_DEBUG" in env:
        text = str(env["APP_DEBUG"]).strip().lower()
        if text in TRUE:
            debug = True
        elif text not in FALSE:
            raise ValueError(f"APP_DEBUG must be a boolean, got {text!r}")
    return Settings(
        host=str(env.get("APP_HOST", "127.0.0.1")).strip(),
        port=_int(env, "APP_PORT", 8000, 1, 65535),
        workers=_int(env, "APP_WORKERS", 2, 1),
        debug=debug,
    )
