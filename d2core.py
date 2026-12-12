"""Read public build data using the D2Core web client's anonymous configuration."""
import base64
from functools import lru_cache
import hmac
import json
import logging
import re
import time
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request, urlopen

from paragon_highlight import prepare_board

SITE = "https://www.d2core.com"


def read(url, body=None, headers=None):
    request = Request(url, data=body, headers={"User-Agent": "Mozilla/5.0", **(headers or {})})
    try:
        response = urlopen(request, timeout=12)
    except HTTPError as error:
        # The SPA entry HTML is served with HTTP 404 on direct planner links.
        if error.code != 404 or not url.startswith(SITE + "/d4/planner?"):
            raise
        response = error
    with response:
        result = response.read(8_000_001)
    if len(result) > 8_000_000:
        raise ValueError("D2Core response exceeds 8 MB")
    return result


@lru_cache(maxsize=1)
def public_client(planner):
    html = read(planner).decode()
    entry = re.search(r'<script\b[^>]*type="module"[^>]*src="(/assets/[\w.-]+\.js)"', html)
    if not entry:
        raise ValueError("D2Core client entry not found")
    script = read(SITE + entry[1]).decode()
    config = re.search(
        r'env:"([\w-]+)",appSign:"([\w-]+)",appSecret:\{appAccessKeyId:(\d+),appAccessKey:"([^"]+)"',
        script,
    )
    if not config:
        raise ValueError("D2Core anonymous client configuration not found")
    # Identify the data URL template by its structure. Bundling can rename the
    # function and its variables whenever D2Core publishes its frontend.
    versions = re.search(
        r'/\$\{\w+\s*\|\|\s*\(\w+\s*\?\s*"(\d{5,})"\s*:\s*"(\d{5,})"\)\}'
        r'/\$\{\w+\}\?env=',
        script,
    )
    if not versions:
        logging.warning("D2Core skill tree data versions could not be found")
    return config.groups(), versions.groups() if versions else (None, None)


def _clean_affix_desc(desc):
    text = re.sub(r"[+\-]?\s*\[[^\]]*\]\s*%?", "", str(desc or ""))
    text = re.sub(r"\s{2,}", " ", text).strip()
    return text


def _load_affix_names(version, lang):
    if not version:
        return {}
    try:
        raw = json.loads(read(f"https://cloudstorage.d2core.com/data/d4/{version}/affix_{lang}.json?env=prod"))
        return {
            entry["key"]: _clean_affix_desc(entry.get("desc"))
            for entry in raw.get("affix") or []
            if isinstance(entry, dict) and entry.get("key") and entry.get("desc")
        }
    except (OSError, KeyError, ValueError, TypeError):
        logging.debug("Could not load D2Core affix names (%s)", lang, exc_info=True)
        return {}


def fetch_d2core(url):
    parsed = urlsplit(url)
    ids = parse_qs(parsed.query).get("bd", [])
    if (parsed.scheme != "https" or parsed.netloc.lower() not in {"d2core.com", "www.d2core.com"}
            or parsed.path.rstrip("/") != "/d4/planner" or len(ids) != 1
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", ids[0])):
        raise ValueError("Invalid D2Core planner URL")
    (env, app, key_id, key), versions = public_client(f"{SITE}/d4/planner?bd={ids[0]}")

    def encode(value):
        return base64.urlsafe_b64encode(value).rstrip(b"=")

    timestamp = int(time.time() * 1000)
    claims = {"data": {}, "timestamp": timestamp, "appAccessKeyId": int(key_id), "appSign": app}
    token = encode(b'{"alg":"HS256","typ":"JWT"}') + b"." + encode(json.dumps(claims).encode())
    signed = (token + b"." + encode(hmac.digest(key.encode(), token, "sha256"))).decode()
    body = json.dumps({
        "action": "functions.invokeFunction",
        "dataVersion": "2020-01-10",
        "env": env,
        "function_name": "function-planner-queryplan",
        "request_data": json.dumps({"bd": ids[0], "enableVariant": True}),
    }).encode()
    response = json.loads(read(f"https://tcb-api.tencentcloudapi.com/web?env={env}", body, {
        "Content-Type": "application/json;charset=UTF-8",
        "Origin": SITE,
        "X-TCB-App-Source": f"timestamp={timestamp};appAccessKeyId={key_id};appSign={app};sign={signed}",
    }))
    build = json.loads(response["data"]["response_data"])["data"]
    if not build.get("is_public") or not build.get("variants"):
        raise ValueError("D2Core build is not publicly available")
    version = versions[0 if build.get("d4DataChannel") == "ptr" else 1]
    nodes = ()
    if version:
        try:
            tree = json.loads(read(
                f"https://cloudstorage.d2core.com/data/d4/{version}/skilltree_zhCN.json?env=prod"
            ))
            positions = []
            for node in tree[build["char"]]["nodes"]:
                reward = node.get("reward") or {}
                if reward.get("id") is None:
                    continue
                key = str(reward["id"])
                if reward.get("mod") is not None:
                    key += f"_{reward['mod']}"
                anchor = reward.get("type") == 0 and reward.get("ranks", 0) > 1
                positions.append((key, node["pos"]["x"] * .1299629623,
                                  node["pos"]["y"] * .2437424455, anchor))
            nodes = tuple(positions)
        except (OSError, KeyError, ValueError, TypeError):
            logging.warning("Could not load D2Core skill tree data for %s", version, exc_info=True)
    profiles, items = [], {}
    board_layouts, board_layouts_en = {}, {}
    if version:
        try:
            paragon = json.loads(read(
                f"https://cloudstorage.d2core.com/data/d4/{version}/paragon_zhCN.json?env=prod"
            ))
            board_layouts = paragon[build["char"]]["board"]
        except (OSError, KeyError, ValueError, TypeError):
            logging.warning("Could not load D2Core Paragon layout data", exc_info=True)
        try:
            paragon_en = json.loads(read(
                f"https://cloudstorage.d2core.com/data/d4/{version}/paragon_enUS.json?env=prod"
            ))
            board_layouts_en = paragon_en[build["char"]]["board"]
        except (OSError, KeyError, ValueError, TypeError):
            logging.debug("Could not load D2Core English Paragon board names", exc_info=True)
    affixes_zh = _load_affix_names(version, "zhCN")
    affixes_en = _load_affix_names(version, "enUS")
    for index, variant in enumerate(build["variants"]):
        gear = {}
        for slot, item in (variant.get("gear") or {}).items():
            if not isinstance(item, dict):
                continue
            key = item.get("key", "")
            is_tracked = "unique" in key.lower() or key.lower().startswith("affix_legendary")
            mods = item.get("mods") or []
            mod_zh = [affixes_zh.get(m.get("name", ""), "") for m in mods if isinstance(m, dict)]
            mod_en = [affixes_en.get(m.get("name", ""), "") for m in mods if isinstance(m, dict)]
            mod_zh = [m for m in mod_zh if m]
            mod_en = [m for m in mod_en if m]
            if is_tracked or item.get("name") or mod_zh or mod_en:
                item_id = f"{index}:{slot}"
                gear[slot] = item_id
                items[item_id] = {
                    "id": key,
                    "name": item.get("name"),
                    "tracked": is_tracked,
                    "itemType": item.get("itemType") or "",
                    "affixes_zh": tuple(mod_zh),
                    "affixes_en": tuple(mod_en),
                }
        boards = sorted(
            (
                {
                    "id": board_id,
                    "nodes": board.get("data") or [],
                    "rotation": board.get("rotate"),
                    "index": board.get("index"),
                    "name_zh": (board_layouts.get(board_id) or {}).get("name") or board_id,
                    "name_en": (board_layouts_en.get(board_id) or {}).get("name") or board_id,
                }
                for board_id, board in (variant.get("paragon") or {}).items()
                if not board.get("deleted")
            ),
            key=lambda entry: (entry["index"] is None, entry["index"] or 0),
        )
        for board in boards:
            layout = board_layouts.get(board["id"])
            if layout:
                board["screenBoard"] = prepare_board(board, layout["data"])
        profiles.append({
            "name": variant.get("name"),
            "items": gear,
            "skillBar": [entry.get("key") for entry in variant.get("equipSkills") or [] if entry],
            "skillTree": {"steps": [{"data": variant.get("skill") or {}}]},
            "paragon": {"steps": [{"data": boards}]} if boards else {},
            "specialization": variant.get("expertise"),
            "talismans": [item.get("key") for item in variant.get("charms") or [] if item],
            "screenNodes": nodes,
        })
    return build.get("title") or ids[0], profiles, items
