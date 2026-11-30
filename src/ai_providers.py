"""Provider-neutral AI transport implementations.

The scheduler is a shared FIFO admission queue; this module owns provider
endpoints/headers/response formats. Importing it never calls a remote endpoint.
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request


KILO_BASE = "https://ai-gateway.kilo.ai/api/v1"
KILO_MODEL = "kilo-auto/free"
ERNIE_MODEL = "baidu/ernie-5.5-flash-preview:free"
ALLOWED_KEYLESS_MODELS = frozenset((KILO_MODEL, ERNIE_MODEL))


class ProviderResponseError(RuntimeError):
    """Provider returned a successful HTTP response without usable content."""


def request_kilo(messages, max_tokens, metrics, *, scheduler=None, model=None, opener=None):
    """One keyless Kilo Free Pool attempt; JSON response, no automatic retries.

    The caller decides whether to fall back. A single attempt avoids spending
    the whole daily workflow on a quota error or transient gateway failure.
    """
    model = model or os.getenv("KILO_MODEL", KILO_MODEL)
    if model not in ALLOWED_KEYLESS_MODELS:
        # Fail closed: unverified catalog IDs might require payment.
        raise ValueError("Model is not in the verified keyless Kilo allowlist")
    base = os.getenv("KILO_BASE_URL", KILO_BASE).rstrip("/")
    if not base.startswith("https://"):
        raise ValueError("Kilo base URL must use HTTPS")
    body = {
        "model": model,
        "messages": messages,
        "stream": False,
        "max_tokens": max_tokens,
        "temperature": 0.2,
    }
    req = urllib.request.Request(
        f"{base}/chat/completions",
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "ai-research-agent/kilo-free-provider",
            "HTTP-Referer": "https://github.com/st930312/ai-research-agent",
            "X-Title": "AI Research Agent",
        },
        method="POST",
    )
    opener = opener or urllib.request.urlopen
    metrics["calls"] += 1
    started = time.monotonic()
    print(f"AI_MODEL_REQUEST provider=kilo model={model} call={metrics['calls']}", flush=True)

    def perform():
        with opener(req, timeout=float(os.getenv("KILO_TIMEOUT_SECONDS", "55"))) as response:
            # Kilo's catalog can be large, but a single completion should not
            # flood logs/memory. Oversized replies fail over to NVIDIA.
            raw = response.read(2_000_001)
            if len(raw) > 2_000_000:
                raise ProviderResponseError("Kilo completion exceeds 2 MB")
            payload = json.loads(raw.decode("utf-8"))
        if not isinstance(payload, dict):
            raise ProviderResponseError("Kilo response is not a JSON object")
        choices = payload.get("choices")
        if not isinstance(choices, list) or not choices:
            raise ProviderResponseError("Kilo response has no choices")
        first = choices[0]
        msg = first.get("message") if isinstance(first, dict) else None
        content = msg.get("content") if isinstance(msg, dict) else None
        if not isinstance(content, str) or not content.strip():
            raise ProviderResponseError("Kilo returned empty content")
        if first.get("finish_reason") == "length":
            raise ProviderResponseError("Kilo output truncated by length limit")
        return content.strip()

    try:
        if scheduler is not None:
            result = scheduler.run(perform, label=f"kilo:{model}")
        else:
            result = perform()
        return result
    finally:
        metrics["latencies"].append({
            "ttfc": None,
            "total": round(time.monotonic() - started, 2),
            "provider": "kilo",
        })
