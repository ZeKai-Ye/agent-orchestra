def load(env):
    return {
        "host": env.get("APP_HOST", "127.0.0.1"),
        "port": env.get("APP_PORT", "8000"),
        "workers": env.get("APP_WORKERS", "2"),
        "debug": env.get("APP_DEBUG", "0"),
    }
