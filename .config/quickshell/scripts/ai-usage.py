#!/usr/bin/env python3
"""Write Grok, Claude, and OpenRouter usage for the Quickshell bar.

Reads the Grok CLI session in ~/.grok/auth.json, the Claude Code session in
~/.claude/.credentials.json, and the OpenRouter management key in
~/.config/openrouter/key. The state file gets percents, reset times, and the
OpenRouter dollar balance only. Tokens are never printed or written there.
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

HOME = Path.home()
STATE_PATH = HOME / ".config/quickshell/state/ai-usage.json"
GROK_AUTH = HOME / ".grok/auth.json"
CLAUDE_AUTH = HOME / ".claude/.credentials.json"
CLAUDE_LOCK = HOME / ".claude/.credentials.json.lock"
GROK_BILLING = "https://cli-chat-proxy.grok.com/v1/billing?format=credits"
CLAUDE_USAGE = "https://api.anthropic.com/api/oauth/usage"
CLAUDE_TOKEN = "https://platform.claude.com/v1/oauth/token"
# Public OAuth client id embedded in Claude Code. Not a secret.
CLAUDE_CLIENT_ID = "9d1c250a-e61b-44d9-88ed-5944d1962f5e"
CLAUDE_BETA = "oauth-2025-04-20"
OPENROUTER_KEY = HOME / ".config/openrouter/key"
OPENROUTER_CREDITS = "https://openrouter.ai/api/v1/credits"
_JWT = re.compile(r"\b[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}\b")
_CLAUDE_BUCKETS = (
    ("five_hour", "5h"),
    ("seven_day", "Week"),
    ("seven_day_opus", "Opus"),
    ("seven_day_sonnet", "Sonnet"),
)
_PLAN_LABELS = {
    "pro": "Pro",
    "max": "Max",
    "team": "Team",
    "enterprise": "Enterprise",
}
_PRODUCTS = {
    "GrokBuild": "Build",
    "GrokChat": "Chat",
    "GrokImagine": "Imagine",
    "GrokTasks": "Tasks",
}


def safe_error(exc: BaseException) -> str:
    text = _JWT.sub("<redacted>", str(exc))
    text = re.sub(r"Bearer\s+\S+", "Bearer <redacted>", text, flags=re.I)
    text = re.sub(r"sk-ant-[A-Za-z0-9_-]+", "<redacted>", text)
    text = re.sub(r"sk-or-[A-Za-z0-9_-]+", "<redacted>", text)
    return text[:160]


def local_when(value: str | None) -> str | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt.astimezone().strftime("%a %H:%M")


def as_percent(value) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    pct = float(value)
    # The billing payload uses 0–100. 1.0 is one percent, not a fraction of the pool.
    if pct < 0:
        return None
    return round(pct, 2)


def http_json(method: str, url: str, headers: dict, body: bytes | None = None, timeout: int = 20):
    req = urllib.request.Request(url, data=body, method=method)
    # Cloudflare error 1010 on platform.claude.com blocks Python-urllib.
    if not any(key.lower() == "user-agent" for key in headers):
        req.add_header("User-Agent", "quickshell-ai-usage")
    for key, value in headers.items():
        req.add_header(key, value)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        host = url.split("/")[2]
        raise RuntimeError(f"HTTP {exc.code} from {host}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError("network error") from exc
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise RuntimeError("usage endpoint returned non-JSON") from exc


def write_state(payload: dict) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, indent=2) + "\n"
    fd, tmp = tempfile.mkstemp(prefix=".ai-usage.", dir=str(STATE_PATH.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fchmod(handle.fileno(), 0o644)
        os.replace(tmp, STATE_PATH)
    except Exception:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


def load_previous() -> dict:
    try:
        data = json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def period_open(meter: dict, now: datetime | None = None) -> bool:
    raw = meter.get("resetsAt")
    if not isinstance(raw, str) or not raw:
        return True
    try:
        end = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return True
    if end.tzinfo is None:
        end = end.replace(tzinfo=timezone.utc)
    return end > (now or datetime.now(timezone.utc))


def meter_or_previous(name: str, fresh: dict, previous: dict) -> dict:
    if "error" not in fresh or fresh.get("percent") is not None:
        return fresh
    old = previous.get(name)
    # A finished week must not stay on the bar. The next window often omits a
    # zero percent, and keeping the old number makes usage look frozen.
    if (
        isinstance(old, dict)
        and isinstance(old.get("percent"), (int, float))
        and not isinstance(old.get("percent"), bool)
        and period_open(old)
    ):
        kept = dict(old)
        kept["stale"] = True
        kept["error"] = fresh["error"]
        return kept
    return fresh


# --------------------------------------------------------------------------
# Grok (grok.com / CLI weekly pool)
# --------------------------------------------------------------------------

def grok_entry(data: dict) -> tuple[str, dict]:
    for key, value in data.items():
        if isinstance(value, dict) and isinstance(value.get("key"), str):
            return key, value
    raise RuntimeError("no Grok session; run grok login")


def token_stale(entry: dict, skew: timedelta = timedelta(minutes=3)) -> bool:
    raw = entry.get("expires_at")
    if not isinstance(raw, str):
        return False
    try:
        exp = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return False
    return exp <= datetime.now(timezone.utc) + skew


def save_grok_token(storage_key: str, entry: dict, access: str, refresh: str, expires_in: int) -> None:
    data = json.loads(GROK_AUTH.read_text(encoding="utf-8"))
    current = data.get(storage_key)
    if not isinstance(current, dict):
        raise RuntimeError("Grok session changed while refreshing")
    current["key"] = access
    current["refresh_token"] = refresh
    current["expires_at"] = (
        datetime.now(timezone.utc) + timedelta(seconds=expires_in)
    ).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    data[storage_key] = current
    text = json.dumps(data, indent=2) + "\n"
    fd, tmp = tempfile.mkstemp(prefix=".auth.", dir=str(GROK_AUTH.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fchmod(handle.fileno(), 0o600)
        os.replace(tmp, GROK_AUTH)
        os.chmod(GROK_AUTH, 0o600)
    except Exception:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


def refresh_grok(storage_key: str, entry: dict) -> str:
    issuer = str(entry.get("oidc_issuer") or "https://auth.x.ai").rstrip("/")
    client_id = entry.get("oidc_client_id")
    refresh = entry.get("refresh_token")
    if not isinstance(client_id, str) or not isinstance(refresh, str):
        raise RuntimeError("Grok session cannot be refreshed; run grok login")
    body = urllib.parse.urlencode({
        "grant_type": "refresh_token",
        "refresh_token": refresh,
        "client_id": client_id,
    }).encode()
    tok = http_json(
        "POST",
        issuer + "/oauth2/token",
        {"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
        body,
    )
    access = tok.get("access_token")
    if not isinstance(access, str) or not access:
        raise RuntimeError("Grok refresh returned no access token")
    new_refresh = tok.get("refresh_token") if isinstance(tok.get("refresh_token"), str) else refresh
    expires_in = int(tok.get("expires_in") or 3600)
    save_grok_token(storage_key, entry, access, new_refresh, expires_in)
    return access


def grok_bearer() -> str:
    if not GROK_AUTH.is_file():
        raise RuntimeError("no Grok session; run grok login")
    data = json.loads(GROK_AUTH.read_text(encoding="utf-8"))
    storage_key, entry = grok_entry(data)
    token = entry["key"]
    if token_stale(entry):
        token = refresh_grok(storage_key, entry)
    return token


def fetch_grok(token: str) -> dict:
    payload = http_json(
        "GET",
        GROK_BILLING,
        {
            "Authorization": f"Bearer {token}",
            "X-XAI-Token-Auth": "xai-grok-cli",
            "Accept": "application/json",
            "User-Agent": "quickshell-ai-usage",
        },
    )
    config = payload.get("config") if isinstance(payload, dict) else None
    if not isinstance(config, dict):
        raise RuntimeError("Grok billing has no config")
    period = config.get("currentPeriod") if isinstance(config.get("currentPeriod"), dict) else {}
    products = []
    raw_products = config.get("productUsage")
    if isinstance(raw_products, list):
        for item in raw_products:
            if not isinstance(item, dict):
                continue
            pct = as_percent(item.get("usagePercent"))
            name = item.get("product")
            if pct is None or not isinstance(name, str):
                continue
            products.append({"name": _PRODUCTS.get(name, name), "percent": pct})
    pct = as_percent(config.get("creditUsagePercent"))
    if pct is None and products:
        pct = round(sum(item["percent"] for item in products), 2)
    reset = period.get("end") if isinstance(period.get("end"), str) else None
    period_type = period.get("type") if isinstance(period.get("type"), str) else ""
    if pct is None:
        # proto3 leaves out a zero float. Until usage is about 1%, an open
        # weekly window has no creditUsagePercent. Grok's own /usage shows 0.
        if "WEEKLY" in period_type and reset:
            pct = 0.0
        else:
            raise RuntimeError("Grok weekly percent was not reported")
    return {
        "percent": pct,
        "resetsAt": reset,
        "resetsLocal": local_when(reset),
        "products": products,
    }


def meter_grok() -> dict:
    token = grok_bearer()
    try:
        return fetch_grok(token)
    except RuntimeError as exc:
        if "HTTP 401" not in str(exc):
            raise
        data = json.loads(GROK_AUTH.read_text(encoding="utf-8"))
        storage_key, entry = grok_entry(data)
        return fetch_grok(refresh_grok(storage_key, entry))


# --------------------------------------------------------------------------
# Claude (Pro/Max plan: 5-hour session and weekly limit)
# --------------------------------------------------------------------------

def epoch_to_dt(value: int) -> datetime:
    seconds = value / 1000 if value >= 100_000_000_000 else float(value)
    return datetime.fromtimestamp(seconds, timezone.utc)


def epoch_from_dt(moment: datetime, sample: int) -> int:
    if sample >= 100_000_000_000:
        return int(moment.timestamp() * 1000)
    return int(moment.timestamp())


def with_claude_lock(fn):
    CLAUDE_LOCK.parent.mkdir(parents=True, exist_ok=True)
    with open(CLAUDE_LOCK, "a+", encoding="utf-8") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        try:
            return fn()
        finally:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def load_claude_oauth() -> dict:
    if not CLAUDE_AUTH.is_file():
        raise RuntimeError("Claude is not signed in; run claude /login")
    data = json.loads(CLAUDE_AUTH.read_text(encoding="utf-8"))
    oauth = data.get("claudeAiOauth") if isinstance(data, dict) else None
    token = oauth.get("accessToken") if isinstance(oauth, dict) else None
    if not isinstance(token, str) or not token:
        raise RuntimeError("Claude is not signed in; run claude /login")
    return oauth


def claude_token_stale(oauth: dict, skew: timedelta = timedelta(minutes=3)) -> bool:
    raw = oauth.get("expiresAt")
    if isinstance(raw, bool) or not isinstance(raw, int):
        return False
    return epoch_to_dt(raw) <= datetime.now(timezone.utc) + skew


def save_claude_oauth(updated: dict) -> None:
    data = json.loads(CLAUDE_AUTH.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise RuntimeError("Claude credentials file is unreadable")
    data["claudeAiOauth"] = updated
    text = json.dumps(data, indent=2) + "\n"
    fd, tmp = tempfile.mkstemp(prefix=".credentials.", dir=str(CLAUDE_AUTH.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
            os.fchmod(handle.fileno(), 0o600)
        os.replace(tmp, CLAUDE_AUTH)
        os.chmod(CLAUDE_AUTH, 0o600)
    except Exception:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


def refresh_claude_locked(oauth: dict) -> str:
    refresh = oauth.get("refreshToken")
    if not isinstance(refresh, str) or not refresh:
        raise RuntimeError("Claude session cannot be refreshed; run claude /login")
    body: dict = {
        "grant_type": "refresh_token",
        "refresh_token": refresh,
        "client_id": CLAUDE_CLIENT_ID,
    }
    scopes = oauth.get("scopes")
    if isinstance(scopes, list) and scopes and all(isinstance(item, str) for item in scopes):
        body["scope"] = " ".join(scopes)
    tok = http_json(
        "POST",
        CLAUDE_TOKEN,
        {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "anthropic-beta": CLAUDE_BETA,
        },
        json.dumps(body).encode(),
    )
    access = tok.get("access_token") if isinstance(tok, dict) else None
    if not isinstance(access, str) or not access:
        raise RuntimeError("Claude refresh returned no access token")
    new_refresh = tok.get("refresh_token") if isinstance(tok.get("refresh_token"), str) else refresh
    expires_in = int(tok.get("expires_in") or 3600)
    sample = oauth.get("expiresAt") if isinstance(oauth.get("expiresAt"), int) else 10**13
    now = datetime.now(timezone.utc)
    updated = dict(oauth)
    updated["accessToken"] = access
    updated["refreshToken"] = new_refresh
    updated["expiresAt"] = epoch_from_dt(now + timedelta(seconds=expires_in), sample)
    raw_refresh_exp = tok.get("refresh_token_expires_in")
    if isinstance(raw_refresh_exp, int) and not isinstance(raw_refresh_exp, bool):
        sample_r = oauth.get("refreshTokenExpiresAt")
        if not isinstance(sample_r, int) or isinstance(sample_r, bool):
            sample_r = sample
        updated["refreshTokenExpiresAt"] = epoch_from_dt(
            now + timedelta(seconds=raw_refresh_exp), sample_r
        )
    scope = tok.get("scope")
    if isinstance(scope, str) and scope.strip():
        updated["scopes"] = scope.split()
    save_claude_oauth(updated)
    return access


def claude_bearer() -> str:
    def locked() -> str:
        oauth = load_claude_oauth()
        if claude_token_stale(oauth):
            return refresh_claude_locked(oauth)
        return oauth["accessToken"]

    return with_claude_lock(locked)


def claude_plan() -> str | None:
    try:
        raw = load_claude_oauth().get("subscriptionType")
    except (OSError, json.JSONDecodeError, RuntimeError):
        return None
    if not isinstance(raw, str) or not raw:
        return None
    return _PLAN_LABELS.get(raw.lower(), raw[:24])


def fetch_claude(token: str) -> dict:
    payload = http_json(
        "GET",
        CLAUDE_USAGE,
        {
            "Authorization": f"Bearer {token}",
            "anthropic-beta": CLAUDE_BETA,
            "Accept": "application/json",
            "User-Agent": "quickshell-ai-usage",
        },
    )
    if not isinstance(payload, dict):
        raise RuntimeError("Claude usage was not reported")
    buckets = []
    for key, label in _CLAUDE_BUCKETS:
        raw = payload.get(key)
        if not isinstance(raw, dict):
            continue
        pct = as_percent(raw.get("utilization"))
        if pct is None:
            continue
        reset = raw.get("resets_at") if isinstance(raw.get("resets_at"), str) else None
        buckets.append({"name": label, "percent": pct, "resetsAt": reset})
    if not buckets:
        raise RuntimeError("Claude usage was not reported")
    # The bar has one number. Show the window closest to its limit.
    # Week wins a tie so it stays comparable with the Grok weekly meter.
    rank = {"Week": 3, "Opus": 2, "Sonnet": 1, "5h": 0}
    chosen = max(buckets, key=lambda item: (item["percent"], rank.get(item["name"], 0)))
    extra = payload.get("extra_usage")
    if isinstance(extra, dict) and extra.get("is_enabled") is True:
        extra_pct = as_percent(extra.get("utilization"))
        if extra_pct is not None:
            buckets.append({"name": "Extra", "percent": extra_pct, "resetsAt": None})
    return {
        "percent": chosen["percent"],
        "window": chosen["name"],
        "resetsAt": chosen["resetsAt"],
        "resetsLocal": local_when(chosen["resetsAt"]),
        "products": [{"name": item["name"], "percent": item["percent"]} for item in buckets],
    }


def meter_claude() -> dict:
    token = claude_bearer()
    try:
        meter = fetch_claude(token)
    except RuntimeError as exc:
        if "HTTP 401" not in str(exc):
            raise

        def locked() -> str:
            oauth = load_claude_oauth()
            if oauth.get("accessToken") != token and not claude_token_stale(oauth):
                return oauth["accessToken"]
            return refresh_claude_locked(oauth)

        meter = fetch_claude(with_claude_lock(locked))
    plan = claude_plan()
    if plan:
        meter["plan"] = plan
    return meter


def money(value: float) -> str:
    return f"{value:.2f}"


def money_compact(value: float) -> str:
    # The vertical bar is about 20px wide. Keep two characters plus a decimal.
    if abs(value) >= 10:
        return str(int(round(value)))
    return f"{value:.1f}"


def meter_openrouter() -> dict:
    if not OPENROUTER_KEY.is_file():
        raise RuntimeError("OpenRouter key missing")
    key = OPENROUTER_KEY.read_text(encoding="utf-8").strip()
    if not key.startswith("sk-or-"):
        raise RuntimeError("OpenRouter key is not a management key")
    payload = http_json(
        "GET",
        OPENROUTER_CREDITS,
        {
            "Authorization": f"Bearer {key}",
            "Accept": "application/json",
            "User-Agent": "quickshell-ai-usage",
        },
    )
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, dict):
        raise RuntimeError("OpenRouter balance was not reported")
    bought = data.get("total_credits")
    used = data.get("total_usage")
    if isinstance(bought, bool) or not isinstance(bought, (int, float)):
        raise RuntimeError("OpenRouter balance was not reported")
    if isinstance(used, bool) or not isinstance(used, (int, float)):
        raise RuntimeError("OpenRouter balance was not reported")
    bought_f = float(bought)
    used_f = float(used)
    left = round(bought_f - used_f, 2)
    if bought_f > 0:
        percent = round(max(0.0, used_f) / bought_f * 100, 2)
    else:
        percent = 100.0 if left <= 0 else 0.0
    return {
        "percent": percent,
        "left": left,
        "label": money_compact(left),
        "leftText": money(left),
        "usedText": money(used_f),
        "boughtText": money(bought_f),
    }


def main() -> int:
    previous = load_previous()
    result: dict = {"asOf": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    failed = 0
    meters = (
        ("grok", meter_grok),
        ("claude", meter_claude),
        ("openrouter", meter_openrouter),
    )
    for name, fn in meters:
        try:
            result[name] = fn()
        except Exception as exc:  # noqa: BLE001 — one meter must not blank the other
            result[name] = meter_or_previous(name, {"error": safe_error(exc)}, previous)
            if result[name].get("percent") is None:
                failed += 1
    write_state(result)
    return 1 if failed == len(meters) else 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:  # noqa: BLE001 — still leave a readable state file
        write_state({
            "asOf": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "grok": {"error": safe_error(exc)},
            "claude": {"error": safe_error(exc)},
            "openrouter": {"error": safe_error(exc)},
        })
        raise SystemExit(1)
