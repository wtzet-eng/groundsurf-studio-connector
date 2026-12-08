"""Non-secret QGIS profile preferences. No account tokens or API keys are persisted."""

import re
from .cloud_providers import CLOUD_PROVIDERS

PREFIX = "GroundSurfConnect/ai/"
PROVIDERS = ("Manual", "Ollama", "llama.cpp", *CLOUD_PROVIDERS)
MODEL = r"[A-Za-z0-9_./:-]{1,160}"


def read(settings):
    provider = settings.value(PREFIX + "provider", "Manual", type=str)
    if provider not in PROVIDERS:
        provider = "Manual"
    models = {}
    for name in PROVIDERS[1:]:
        model = settings.value(PREFIX + "model/" + name, "", type=str)
        models[name] = (
            model if re.fullmatch(MODEL, model) and not model.lower().endswith("cloud") else ""
        )
    port = settings.value(PREFIX + "llamaPort", 8080, type=int)
    if not 1 <= port <= 65535:
        port = 8080
    return dict(
        provider=provider,
        models=models,
        port=port,
        local_only=settings.value(PREFIX + "ollamaLocalOnly", False, type=bool),
        enabled=settings.value(PREFIX + "enabled", True, type=bool),
    )


def save(settings, provider, models, port, local_only):
    settings.setValue(PREFIX + "provider", provider if provider in PROVIDERS else "Manual")
    for name in PROVIDERS[1:]:
        model = models.get(name, "")
        if (
            isinstance(model, str)
            and re.fullmatch(MODEL, model)
            and not model.lower().endswith("cloud")
        ):
            settings.setValue(PREFIX + "model/" + name, model)
        else:
            settings.setValue(PREFIX + "model/" + name, "")
    settings.setValue(
        PREFIX + "llamaPort", port if type(port) is int and 1 <= port <= 65535 else 8080
    )
    settings.setValue(PREFIX + "ollamaLocalOnly", bool(local_only))


def ready(kind, models, ports, local_only, api_key):
    model = models.get(kind, "")
    if not isinstance(model, str) or not re.fullmatch(MODEL, model):
        return False
    if kind in CLOUD_PROVIDERS:
        return bool(api_key)
    return bool(
        kind in ("Ollama", "llama.cpp")
        and not model.lower().endswith("cloud")
        and type(ports.get(kind)) is int
        and 1 <= ports[kind] <= 65535
        and (kind != "Ollama" or local_only)
    )
