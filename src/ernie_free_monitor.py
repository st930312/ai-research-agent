"""Daily ERNIE-free catalog monitor with state persisted in a GitHub Issue.

A missing/paid ERNIE model sends one Discord alert per *removal episode*.
The issue stays open while unavailable and closes when free access returns.
Catalog fetch errors never count as removals. No message on healthy startup.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request

from .ai_providers import ERNIE_MODEL, KILO_BASE

MARKER = "<!-- ai-research-agent:ernie-free-removed -->"
ISSUE_TITLE = "[AI monitor] ERNIE 5.5 Flash no longer free on Kilo"


def fetch_json(url, *, headers=None, timeout=30, opener=None):
    opener = opener or urllib.request.urlopen
    req = urllib.request.Request(url, headers=headers or {})
    with opener(req, timeout=timeout) as response:
        data = response.read(6_000_001)
        if len(data) > 6_000_000:
            raise RuntimeError("Catalog exceeded response-size limit")
        return json.loads(data.decode("utf-8"))


def ernie_free_state(catalog):
    """Return True / False; raise for invalid API payload (never infer removal)."""
    if not isinstance(catalog, dict) or not isinstance(catalog.get("data"), list):
        raise ValueError("Invalid Kilo models catalog; removal not established")
    rows = catalog["data"]
    if not rows or any(not isinstance(row, dict) or not isinstance(row.get("id"), str)
                       for row in rows):
        raise ValueError("Malformed/empty Kilo models catalog; removal not established")
    matching = [row for row in rows if row["id"] == ERNIE_MODEL]
    if not matching:
        return False
    if len(matching) != 1 or not isinstance(matching[0].get("isFree"), bool):
        raise ValueError("Ambiguous ERNIE free status; removal not established")
    return matching[0]["isFree"]


def issue_request(method, path, token, *, body=None, opener=None):
    opener = opener or urllib.request.urlopen
    req = urllib.request.Request(
        "https://api.github.com" + path,
        data=json.dumps(body).encode("utf-8") if body is not None else None,
        headers={"Authorization": f"Bearer {token}",
                 "Accept": "application/vnd.github+json",
                 "Content-Type": "application/json",
                 "User-Agent": "AIResearchAgent-ErnieFreeMonitor"},
        method=method,
    )
    with opener(req, timeout=30) as response:
        return json.load(response)


def find_open_alert(repo, token, *, api=issue_request):
    # Check all pages, so an older alert is not lost in a busy issue tracker.
    page = 1
    while True:
        issues = api("GET", f"/repos/{repo}/issues?state=open&per_page=100&page={page}", token)
        if not isinstance(issues, list):
            raise ValueError("GitHub issues response must be a list")
        for issue in issues:
            if "pull_request" not in issue and MARKER in (issue.get("body") or ""):
                return issue
        if len(issues) < 100:
            return None
        page += 1


def send_discord_alert(webhook, *, opener=None):
    if not webhook.startswith(("https://discord.com/api/webhooks/",
                               "https://discordapp.com/api/webhooks/")):
        raise ValueError("Missing or invalid Discord webhook")
    opener = opener or urllib.request.urlopen
    content = (
        "🚨 **AI 免費模型下架提醒**\n"
        "Kilo 的模型清單已不再將 **ERNIE 5.5 Flash Preview** "
        f"（`{ERNIE_MODEL}`）列為免費。\n"
        "日報將依備援順序使用 **NVIDIA → kilo-auto/free**（可用時）。\n"
        "此通知只在狀態首次轉為非免費時發送；恢復後若再次移除才會重發。"
    )
    req = urllib.request.Request(
        webhook, data=json.dumps({"content": content,
                                  "allowed_mentions": {"parse": []}},
                                 ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json",
                 "User-Agent": "AIResearchAgent-ErnieFreeMonitor"},
        method="POST",
    )
    try:
        with opener(req, timeout=20) as response:
            if response.status not in (200, 204):
                raise RuntimeError(f"Discord alert rejected: HTTP {response.status}")
    except urllib.error.HTTPError as exc:
        # Avoid writing the secret webhook URL into public Actions logs.
        raise RuntimeError(f"Discord alert rejected: HTTP {exc.code}") from None
    except urllib.error.URLError:
        raise RuntimeError("Discord alert network failure") from None


def check_once(*, catalog=None, api=issue_request, notify=send_discord_alert,
               repo=None, token=None, webhook=None):
    repo = repo or os.environ.get("GITHUB_REPOSITORY", "")
    token = token or os.environ.get("GH_TOKEN", "")
    webhook = webhook if webhook is not None else os.environ.get("DISCORD_WEBHOOK_URL", "")
    if not repo or not token:
        raise RuntimeError("GITHUB_REPOSITORY and GH_TOKEN are required")

    if catalog is None:
        catalog = fetch_json(KILO_BASE + "/models",
                             headers={"User-Agent": "AIResearchAgent-ErnieFreeMonitor"})
    free = ernie_free_state(catalog)
    alert = find_open_alert(repo, token, api=api)
    if free:
        if alert:
            api("PATCH", f"/repos/{repo}/issues/{alert['number']}", token,
                body={"state": "closed", "state_reason": "completed"})
            print("ERNIE_FREE_RESTORED alert_issue_closed=true", flush=True)
        else:
            print("ERNIE_FREE_OK alert_issue_open=false", flush=True)
        return "free"

    if alert:
        print(f"ERNIE_NOT_FREE_ALREADY_ALERTED issue={alert['number']}", flush=True)
        return "already_alerted"

    # Discord must succeed before we record the alert as sent. If it fails,
    # retry next scheduled run instead of silently losing the notification.
    notify(webhook)
    created = api("POST", f"/repos/{repo}/issues", token,
                  body={"title": ISSUE_TITLE,
                        "body": MARKER + "\n"
                                "Open while ERNIE is not explicitly free in Kilo's catalog.\n"
                                "Created after the Discord notification was sent."})
    print(f"ERNIE_NOT_FREE_ALERT_SENT issue={created['number']}", flush=True)
    return "alerted"


def main():
    check_once()


if __name__ == "__main__":
    main()
