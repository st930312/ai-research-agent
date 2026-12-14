"""Standalone keyless Kilo Free Pool probe. NOT wired into production services.

Usage:
    python -m scripts.probe_kilo_free
No API key, Discord webhook, or Neon database required.
"""
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request
from typing import Any

BASE = "https://ai-gateway.kilo.ai/api/v1"
HEADERS = {
    "Accept": "application/json",
    "User-Agent": "ai-research-agent/kilo-probe-0.1",
    "http-referer": "https://github.com/st930312/ai-research-agent",
    "x-title": "AI Research Agent Kilo Probe",
}


def request_json(url: str, payload: dict[str, Any] | None = None,
                 *, timeout: int = 25, opener=None) -> tuple[int, dict[str, Any]]:
    opener = opener or urllib.request.urlopen
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    request = urllib.request.Request(
        url, data=body, method="POST" if body is not None else "GET",
        headers={**HEADERS, **({"Content-Type": "application/json"} if body else {})},
    )
    try:
        with opener(request, timeout=timeout) as response:
            status = response.status
            text = response.read(6_000_000).decode("utf-8", errors="replace")
    except urllib.error.HTTPError as error:
        status = error.code
        text = error.read(300_000).decode("utf-8", errors="replace")
    try:
        result = json.loads(text)
    except ValueError:
        result = {"raw_excerpt": text[:400]}
    return status, result


def free_models(payload: dict[str, Any]) -> list[str]:
    rows = payload.get("data")
    if not isinstance(rows, list):
        return []
    return [row["id"] for row in rows
            if isinstance(row, dict) and row.get("isFree") is True
            and isinstance(row.get("id"), str) and row["id"]]


def pick_deepseek(models: list[str]) -> str | None:
    candidates = [m for m in models if "deepseek" in m.lower()]
    if not candidates:
        return None
    # Deterministic preference for the chat-oriented models.
    return sorted(candidates, key=lambda m: (
        "chat" not in m.lower() and "v4" not in m.lower(),
        len(m), m,
    ))[0]


def probe() -> int:
    print("KILO_PROBE_START provider=kilo free_pool=true keyless=true")
    try:
        status, listing = request_json(f"{BASE}/models", timeout=20)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        print(f"KILO_LIST_FAIL error={type(exc).__name__} detail={str(exc)[:160]}")
        return 2
    if status != 200:
        print(f"KILO_LIST_FAIL status={status} payload={str(listing)[:350]}")
        return 2
    rows = listing.get("data")
    if "raw_excerpt" in listing:
        print(f"KILO_NON_JSON_BODY excerpt={json.dumps(listing['raw_excerpt'][:350])}")
        return 3
    print("KILO_LIST_SHAPE"
          f" keys={sorted(list(listing.keys()))[:18]}"
          f" data_type={type(rows).__name__}"
          f" data_count={len(rows) if isinstance(rows, list) else -1}"
          f" first_row_keys={sorted(list(rows[0].keys()))[:25] if isinstance(rows, list) and rows and isinstance(rows[0], dict) else []}"
          f" first_ids={[item.get('id') for item in rows[:5] if isinstance(item, dict)] if isinstance(rows, list) else []}"
          f" first_free_flags={[item.get('isFree', '<missing>') for item in rows[:5] if isinstance(item, dict)] if isinstance(rows, list) else []}"
          f" response_error={str(listing.get('error'))[:180] if listing.get('error') else None}")
    models = free_models(listing)
    deepseek = pick_deepseek(models)
    print("KILO_LIST_OK"
          f" free_count={len(models)}"
          f" deepseek_free={bool(deepseek)}"
          f" deepseek_candidates={json.dumps([m for m in models if 'deepseek' in m.lower()], ensure_ascii=False)}")
    if not models:
        print("KILO_NO_FREE_MODELS")
        return 3

    # Test DeepSeek if offered; otherwise test one listed free model to
    # distinguish "no DeepSeek" from "Kilo doesn't work at all".
    model = deepseek or models[0]
    print(f"KILO_CHAT_START model={model} priority={'deepseek' if deepseek else 'other_free'}")
    body = {
        "model": model,
        "messages": [
            {"role": "system", "content": "請用繁體中文簡短回答。"},
            {"role": "user", "content": "一句話說明：台股休市日為什麼仍可參考前一交易日的資訊？"},
        ],
        "max_tokens": 220,
        "temperature": 0.2,
        "stream": False,
    }
    try:
        status, result = request_json(f"{BASE}/chat/completions", body, timeout=50)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        print(f"KILO_CHAT_FAIL error={type(exc).__name__} detail={str(exc)[:160]}")
        return 4
    if status != 200:
        print(f"KILO_CHAT_FAIL status={status} model={model} payload={str(result)[:500]}")
        return 4
    choices = result.get("choices")
    answer = ""
    if isinstance(choices, list) and choices:
        first = choices[0]
        if isinstance(first, dict):
            answer = str(first.get("message", {}).get("content") or "")
    if not answer.strip():
        print(f"KILO_CHAT_EMPTY model={model} response_excerpt={str(result)[:500]}")
        return 5
    print(f"KILO_CHAT_OK model={model} chars={len(answer)} answer={json.dumps(answer[:350], ensure_ascii=False)}")
    print(f"KILO_RESULT kilo_usable=true deepseek_usable={bool(deepseek)}")
    return 0


if __name__ == "__main__":
    sys.exit(probe())
