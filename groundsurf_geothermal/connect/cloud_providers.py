"""Fixed provider routes; no keys, model execution or arbitrary endpoints."""
from types import MappingProxyType
from urllib.parse import urlsplit

ENDPOINTS = MappingProxyType({
    "OpenAI API": "https://api.openai.com/v1/responses",
    "Mistral API": "https://api.mistral.ai/v1/chat/completions",
    "Gemini API": "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
    "xAI Grok API": "https://api.x.ai/v1/responses",
})
CLOUD_PROVIDERS = tuple(ENDPOINTS)


def destination(kind):
    if kind == "ChatGPT":
        kind = "OpenAI API"
    if kind not in ENDPOINTS:
        raise ValueError("Unknown cloud provider.")
    return urlsplit(ENDPOINTS[kind]).hostname


class SessionKeys:
    """Credentials stay separated by provider and only in memory."""
    def __init__(self):
        self._keys = {}

    def get(self, kind):
        return self._keys.get(kind, "") if kind in ENDPOINTS else ""

    def set(self, kind, value):
        if kind not in ENDPOINTS:
            raise ValueError("Choose a supported API provider.")
        if not isinstance(value, str) or len(value) > 4096 or any(c.isspace() for c in value):
            raise ValueError("Invalid session API key.")
        if value:
            self._keys[kind] = value
        else:
            self._keys.pop(kind, None)

    def clear(self):
        self._keys.clear()
