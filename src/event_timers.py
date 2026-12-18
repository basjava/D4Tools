"""Fetch and compute live Diablo IV world event timers (Helltide, World Boss, Legion)."""
from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import re
import threading
import time
from urllib.request import Request, urlopen

ORIGIN = "https://helltides.com"
CACHE = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "D4HelltideOverlay"

DEFAULT_RTDB_MIRRORS = (
    "https://helltides-7e530-r1.firebaseio.com/",
    "https://helltides-7e530-r2.firebaseio.com/",
    "https://helltides-7e530-r3.firebaseio.com/",
)
DIABLO4_LIFE_URL = "https://diablo4.life/api/trackers/list"
TIMERS_CACHE = CACHE / "event-timers.json"

# Base game Helltide: starts on the hour, lasts 55 minutes, then a 5 minute cooldown.
# Expansion zones (Nahantu / Skovos): same 55 minute window, but starting at :30.
HELLTIDE_ACTIVE_SECONDS = 55 * 60
HELLTIDE_PERIOD_SECONDS = 60 * 60
EXPANSION_HELLTIDE_OFFSET_SECONDS = 30 * 60
EXPANSION_HELLTIDE_ACTIVE_SECONDS = 55 * 60
BASE_HELLTIDE_ZONES = frozenset(("fractured_peaks", "scosglen", "dry_steppes", "kehjistan", "hawezar"))
EXPANSION_HELLTIDE_ZONES = frozenset(("nahantu", "skovos"))
WORLD_BOSS_ACTIVE_SECONDS = 15 * 60
LEGION_ACTIVE_SECONDS = 3 * 60
URGENT_SECONDS = 5 * 60

ZONES_ZH = {
    "fractured_peaks": "破碎群峰",
    "scosglen": "索格伦",
    "dry_steppes": "干燥平原",
    "kehjistan": "凯基斯坦",
    "hawezar": "哈维泽",
    "nahantu": "纳汉图",
}

BOSSES_ZH = {
    "Ashava": "艾萨瓦",
    "Ashava, the Pestilent": "瘟疫艾萨瓦",
    "Avarice": "贪欲",
    "Avarice, the Gold Cursed": "诅咒黄金贪欲",
    "Wandering Death": "漫游死亡",
    "Azmodan": "阿兹莫丹",
}


def parse_iso_timestamp(value):
    """Parse an ISO-8601 UTC timestamp string or numeric epoch into Unix seconds."""
    if isinstance(value, (int, float)):
        return value / 1000.0 if value > 1e11 else float(value)
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.timestamp()


def helltide_cycle_bounds(now, offset_seconds=0, active_seconds=HELLTIDE_ACTIVE_SECONDS):
    """Compute a deterministic hourly Helltide window.

    Returns (active, start, end). ``active_seconds`` shorter than the hourly period leaves a
    cooldown gap; a full-period value means the event is always up.
    """
    shifted = now - offset_seconds
    cycle_start = (shifted - (shifted % HELLTIDE_PERIOD_SECONDS)) + offset_seconds
    active_end = cycle_start + active_seconds
    if now < active_end:
        return True, cycle_start, active_end
    next_start = cycle_start + HELLTIDE_PERIOD_SECONDS
    return False, next_start, next_start + active_seconds


def format_countdown(seconds):
    """Format a non-negative duration as M:SS, MM:SS, or H:MM:SS."""
    total = max(0, int(seconds))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def _fetch_text(url, timeout=8):
    request = Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urlopen(request, timeout=timeout) as response:
        data = response.read(2_000_001)
    if len(data) > 2_000_000:
        raise ValueError(f"Response too large: {url}")
    return data.decode("utf-8", "ignore")


def discover_rtdb_mirrors():
    """Discover public Helltides.com Firebase RTDB read mirrors from the landing HTML."""
    try:
        html = _fetch_text(ORIGIN + "/", timeout=8)
    except Exception:
        return DEFAULT_RTDB_MIRRORS
    mirrors = re.findall(r'firebase_dbRead_\d+:"(https://[^"]+)"', html)
    valid = tuple(dict.fromkeys(m if m.endswith("/") else m + "/" for m in mirrors))
    return valid or DEFAULT_RTDB_MIRRORS


def fetch_remote_schedule():
    """Fetch live Helltide, World Boss, and Legion payloads from public endpoints."""
    mirrors = discover_rtdb_mirrors()
    last_error = None
    for base in mirrors:
        try:
            helltide = json.loads(_fetch_text(base + "helltide.json"))
            world_boss = json.loads(_fetch_text(base + "world_boss.json"))
            legion = json.loads(_fetch_text(base + "legion.json"))
            return {
                "fetched_at": time.time(),
                "helltide": helltide if isinstance(helltide, dict) else {},
                "world_boss": world_boss if isinstance(world_boss, dict) else {},
                "legion": legion if isinstance(legion, dict) else {},
            }
        except Exception as exc:
            last_error = exc
    # Secondary fallback for World Boss via diablo4.life.
    try:
        payload = json.loads(_fetch_text(DIABLO4_LIFE_URL))
        boss = payload.get("worldBoss") or payload.get("nextWorldBoss") or {}
        if isinstance(boss, dict) and boss.get("time"):
            return {
                "fetched_at": time.time(),
                "helltide": {},
                "world_boss": {"boss": boss.get("name", ""), "startTime": boss["time"]},
                "legion": {},
            }
    except Exception as exc:
        last_error = exc
    if last_error is not None:
        raise last_error
    raise RuntimeError("No event schedule endpoint responded")


def evaluate_helltide(data, now, offset_seconds=0, active_seconds=HELLTIDE_ACTIVE_SECONDS):
    """Return (active, seconds_left, zone_id) for Helltide."""
    start = parse_iso_timestamp(data.get("startTime"))
    end = parse_iso_timestamp(data.get("endTime"))
    zone = data.get("zone") or ""
    if start is not None and end is not None and now < end:
        if now >= start:
            return True, end - now, zone
        return False, start - now, zone
    active, target_start, target_end = helltide_cycle_bounds(
        now, offset_seconds=offset_seconds, active_seconds=active_seconds
    )
    remaining = (target_end - now) if active else (target_start - now)
    return active, remaining, ""


def _evaluate_expansion_helltide(data, now):
    return evaluate_helltide(
        data.get("helltide_expansion") or {},
        now,
        offset_seconds=EXPANSION_HELLTIDE_OFFSET_SECONDS,
        active_seconds=EXPANSION_HELLTIDE_ACTIVE_SECONDS,
    )


def evaluate_timed_event(data, now, active_window):
    """Return (active, seconds_left, detail_text) for World Boss or Legion."""
    start = parse_iso_timestamp(data.get("startTime"))
    next_time = parse_iso_timestamp(data.get("nextTime"))
    detail = data.get("boss") or ""
    if start is not None:
        if now < start:
            return False, start - now, detail
        if now < start + active_window:
            return True, (start + active_window) - now, detail
    if next_time is not None and now < next_time:
        return False, next_time - now, ""
    if next_time is not None and now < next_time + active_window:
        return True, (next_time + active_window) - now, ""
    return None


def localize_boss(name, english):
    if not name:
        return ""
    if english:
        return name.split(",")[0]
    return BOSSES_ZH.get(name, BOSSES_ZH.get(name.split(",")[0], name.split(",")[0]))


class EventTimerStore:
    """Thread-safe background poller and cache for Diablo IV world event timers."""

    def __init__(self, cache_path=TIMERS_CACHE):
        self.cache_path = cache_path
        self._lock = threading.Lock()
        self._data = self._load_cache()
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread = None
        self._last_refresh = 0.0

    def _load_cache(self):
        try:
            data = json.loads(self.cache_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except (OSError, ValueError):
            pass
        return {}

    def _save_cache(self, data):
        try:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            self.cache_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        except OSError:
            logging.debug("Could not write event timer cache", exc_info=True)

    def start(self):
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="event-timers", daemon=True)
        self._thread.start()

    def close(self):
        self._stop.set()
        self._wake.set()

    def request_refresh(self):
        self._wake.set()

    def _run(self):
        backoff = 15.0
        while not self._stop.is_set():
            try:
                fresh = fetch_remote_schedule()
                with self._lock:
                    self._data = fresh
                    self._last_refresh = time.monotonic()
                self._save_cache(fresh)
                backoff = 15.0
                wait_seconds = 60.0
            except Exception:
                logging.debug("Failed to refresh event schedule", exc_info=True)
                wait_seconds = backoff
                backoff = min(180.0, backoff * 2)
            self._wake.wait(wait_seconds)
            self._wake.clear()

    def snapshot(self, english=False, show_helltide=True, show_boss=True, show_legion=True):
        """Return renderable timer entries: ((kind, label, state), ...)."""
        now = time.time()
        with self._lock:
            data = dict(self._data)
            last_refresh = self._last_refresh

        entries = []
        stale = False

        if show_helltide:
            active, secs, _zone = evaluate_helltide(data.get("helltide") or {}, now)
            exp_active, exp_secs, _exp_zone = _evaluate_expansion_helltide(data, now)
            prefix = "HT" if english else "狂潮"
            exp_prefix = "Exp" if english else "资料片"
            base_text = format_countdown(secs) if active else f"+{format_countdown(secs)}"
            exp_text = format_countdown(exp_secs) if exp_active else f"+{format_countdown(exp_secs)}"
            text = f"{prefix} {base_text} / {exp_prefix} {exp_text}"
            if active or exp_active:
                state = "active"
            else:
                state = "urgent" if min(secs, exp_secs) <= URGENT_SECONDS else "normal"
            entries.append(("helltide", text, state))

        if show_boss:
            boss_state = evaluate_timed_event(data.get("world_boss") or {}, now, WORLD_BOSS_ACTIVE_SECONDS)
            prefix = "Boss" if english else "首领"
            if boss_state is None:
                stale = True
                entries.append(("boss", f"{prefix} --:--", "muted"))
            else:
                active, secs, _boss = boss_state
                if active:
                    entries.append(("boss", f"{prefix} {format_countdown(secs)}", "active"))
                else:
                    state = "urgent" if secs <= URGENT_SECONDS else "normal"
                    entries.append(("boss", f"{prefix} {format_countdown(secs)}", state))

        if show_legion:
            legion_state = evaluate_timed_event(data.get("legion") or {}, now, LEGION_ACTIVE_SECONDS)
            prefix = "Legion" if english else "军团"
            if legion_state is None:
                stale = True
                entries.append(("legion", f"{prefix} --:--", "muted"))
            else:
                active, secs, _ = legion_state
                if active:
                    entries.append(("legion", f"{prefix} {format_countdown(secs)}", "active"))
                else:
                    state = "urgent" if secs <= URGENT_SECONDS else "normal"
                    entries.append(("legion", f"{prefix} {format_countdown(secs)}", state))

        if stale and time.monotonic() - last_refresh > 20.0:
            self.request_refresh()

        return tuple(entries)

    def active_helltide_zones(self):
        """Return eligible region IDs for the active base and expansion windows."""
        now = time.time()
        with self._lock:
            data = dict(self._data)
        active, _, zone = evaluate_helltide(data.get("helltide") or {}, now)
        exp_active, _, exp_zone = _evaluate_expansion_helltide(data, now)
        zones = set()
        if active:
            zones.update((zone,) if zone else BASE_HELLTIDE_ZONES)
        if exp_active:
            # The public schedule omits expansion locations. Keep both candidates during its active window.
            zones.update((exp_zone,) if exp_zone else EXPANSION_HELLTIDE_ZONES)
        return zones
