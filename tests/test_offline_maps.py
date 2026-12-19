import json
import threading
from unittest.mock import Mock
from urllib.error import URLError

import cv2
import numpy as np
import pytest

import helltides_data as maps


@pytest.fixture
def sources(tmp_path, monkeypatch):
    cache, bundle = tmp_path / "cache", tmp_path / "bundle"
    monkeypatch.setattr(maps, "CACHE", cache)
    monkeypatch.setattr(maps, "MANIFEST", cache / "maps.json")
    monkeypatch.setattr(maps, "bundled_map_dir", lambda: bundle)
    return cache, bundle


def write_snapshot(directory, name="fractured_peaks", write_image=True):
    directory.mkdir(parents=True, exist_ok=True)
    region = {"id": name, "path": "/images/map/map.png", "size": [32, 32],
              "markers": {"worm": [[10, 10]]}}
    (directory / "maps.json").write_text(json.dumps([region]), encoding="utf-8")
    if write_image:
        terrain = np.random.default_rng(7).integers(0, 240, size=(32, 32), dtype=np.uint8)
        assert cv2.imwrite(str(directory / "map.png"), terrain)
    return region


def test_fresh_cache_wins_and_needs_no_network(sources, monkeypatch):
    cache, bundle = sources
    write_snapshot(cache, "cached")
    write_snapshot(bundle, "bundled")
    refresh = Mock(side_effect=AssertionError("no network should be used"))
    monkeypatch.setattr(maps, "refresh_map_snapshot", refresh)
    published = []
    maps.stream_map_updates(published.append, threading.Event())
    assert [m[0][0] for m in published] == ["cached"]
    refresh.assert_not_called()


def test_incomplete_cache_falls_back_to_bundle(sources):
    cache, bundle = sources
    write_snapshot(cache, write_image=False)
    write_snapshot(bundle, "bundled")
    snapshot, fresh = maps.local_map_snapshot()
    assert snapshot[0][0] == "bundled"
    assert not fresh


def test_local_pack_precedes_bundle(sources):
    cache, bundle = sources
    write_snapshot(cache / "offline-maps", "local")
    write_snapshot(bundle, "bundled")
    snapshot, _ = maps.local_map_snapshot()
    assert snapshot[0][0] == "local"


def test_offline_snapshot_is_published_before_network_recovers(sources, monkeypatch):
    _, bundle = sources
    write_snapshot(bundle, "bundled")
    first_request = threading.Event()
    stop = threading.Event()
    published = []
    refresh = Mock(side_effect=[
        URLError("offline"),
        [("online", None, None, ())],
    ])

    def download():
        first_request.set()
        assert published[0][0][0] == "bundled"
        return refresh()

    monkeypatch.setattr(maps, "refresh_map_snapshot", download)
    maps.stream_map_updates(published.append, stop, retry_seconds=0)
    assert first_request.is_set()
    assert [m[0][0] for m in published] == ["bundled", "online"]


def test_first_run_offline_yields_no_snapshot_and_retries(sources, monkeypatch, caplog):
    monkeypatch.setattr(maps, "refresh_map_snapshot", Mock(side_effect=URLError("offline")))
    stop = Mock()
    stop.is_set.return_value = False
    stop.wait.return_value = True
    publish = Mock()
    maps.stream_map_updates(publish, stop)
    publish.assert_not_called()
    stop.wait.assert_called_once_with(maps.MAP_RETRY_SECONDS)
    assert "other overlays continue" in caplog.text


def test_refresh_failure_does_not_replace_last_working_images(sources, monkeypatch):
    cache, _ = sources
    region = write_snapshot(cache)
    image = cache / "map.png"
    previous_image = image.read_bytes()
    previous_manifest = (cache / "maps.json").read_bytes()
    monkeypatch.setattr(maps, "refresh", lambda: [
        region, dict(region, id="other", path="/images/map/other.png"),
    ])
    new_image = cv2.imencode(".png", np.full((32, 32), 74, dtype=np.uint8))[1].tobytes()
    monkeypatch.setattr(maps, "fetch", Mock(side_effect=[new_image, URLError("offline")]))
    with pytest.raises(URLError):
        maps.refresh_map_snapshot()
    assert image.read_bytes() == previous_image
    assert (cache / "maps.json").read_bytes() == previous_manifest
