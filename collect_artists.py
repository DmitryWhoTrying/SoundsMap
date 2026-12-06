#!/usr/bin/env python3
"""Collect raw Spotify artist records until 50 artists are saved.

Endpoints taken from the command file only:
  GET /v1/search?q=&type=artist
  GET /v1/artists/{id}
  GET /v1/artists/{id}/albums
  GET /v1/albums/{id}/tracks

Related artists are forbidden for now and are not requested at all.

The command file has no shared-tracks endpoint. A collaboration link is
another artist listed on a track (album tracks response).

Credentials, never hardcoded:
  SPOTIFY_API_KEY or SPOTIFY_ACCESS_TOKEN
  or SPOTIFY_CLIENT_ID and SPOTIFY_CLIENT_SECRET
A .env file next to this script is loaded if present.

data/raw is cleared at the start of every run.
"""

import base64
import hashlib
import json
import os
import shutil
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import ssl, certifi

ROOT = Path(__file__).resolve().parent
RAW = ROOT / "data" / "raw"
CACHE = ROOT / "data" / "cache"
LOG_PATH = ROOT / "data" / "collection_log.jsonl"
REPORT_PATH = ROOT / "data" / "report.txt"
TARGET = 50
API = "https://api.spotify.com/v1"
MIN_INTERVAL = 1
ALBUM_PAGE_SIZE = 10
ALBUM_TARGET = 50


def utc_now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_dotenv(path):
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        os.environ.setdefault(key.strip(), val.strip().strip('"').strip("'"))


def load_seeds(path):
    text = Path(path).read_text(encoding="utf-8")
    text = text.replace("\u2028", "\n").replace("\u2029", "\n")
    return [line.strip() for line in text.splitlines() if line.strip()]


def looks_like_spotify_id(value):
    return len(value) == 22 and value.isalnum()


def filled(value):
    if value is None or value == "" or value == []:
        return False
    return True


class Collector:
    def __init__(self):
        self.token = None
        self.token_deadline = 0
        self.static_token = False
        self.client_id = None
        self.client_secret = None
        self.last_request = 0.0
        self.cache = {}
        self.saved_urls = {}
        self.log_fh = None
        self.seq = 0
        self.collected = []
        self.seen_ids = set()
        self.queued_ids = set()
        self.queue = []
        self.unique_links = set()
        self.link_observations = 0
        self.errors = []
        self.empty = []
        self.stopped_reason = ""

    def log(self, event, **fields):
        record = {"ts": utc_now(), "event": event, **fields}
        self.log_fh.write(json.dumps(record, ensure_ascii=False) + "\n")
        self.log_fh.flush()

    def auth(self):
        key = os.environ.get("SPOTIFY_API_KEY") or os.environ.get("SPOTIFY_ACCESS_TOKEN")
        if key:
            self.token = key.strip()
            self.static_token = True
            self.token_deadline = float("inf")
            return
        self.client_id = os.environ.get("SPOTIFY_CLIENT_ID")
        self.client_secret = os.environ.get("SPOTIFY_CLIENT_SECRET")
        if not self.client_id or not self.client_secret:
            sys.exit(
                "Missing credentials. Set SPOTIFY_API_KEY, or both "
                "SPOTIFY_CLIENT_ID and SPOTIFY_CLIENT_SECRET."
            )
        self.refresh_token()

    def refresh_token(self):
        basic = base64.b64encode(
            f"{self.client_id}:{self.client_secret}".encode()
        ).decode()
        data = urllib.parse.urlencode({"grant_type": "client_credentials"}).encode()
        req = urllib.request.Request(
            "https://accounts.spotify.com/api/token",
            data=data,
            headers={
                "Authorization": f"Basic {basic}",
                "Content-Type": "application/x-www-form-urlencoded",
            },
        )
        ctx = ssl.create_default_context(cafile=certifi.where())
        with urllib.request.urlopen(req, timeout=30, context=ctx) as resp:
            body = json.loads(resp.read().decode())
        self.token = body["access_token"]
        self.token_deadline = time.time() + int(body.get("expires_in", 3600)) - 60

    def ensure_token(self):
        if not self.static_token and time.time() >= self.token_deadline:
            self.refresh_token()

    def clear_raw(self):
        if not RAW.is_dir():
            return 0
        removed = 0
        for path in RAW.iterdir():
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(path)
            else:
                path.unlink()
            removed += 1
        return removed

    @staticmethod
    def cache_path(kind, url):
        digest = hashlib.sha1(url.encode()).hexdigest()
        return CACHE / f"{kind}_{digest}.json"

    @staticmethod
    def write_json(path, payload):
        """Write atomically so an interrupted run cannot corrupt the cache."""
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{path.name}.tmp")
        tmp.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        os.replace(tmp, path)

    def sync_cache_from_raw(self):
        """Copy successful responses left in raw/ into the persistent cache."""
        CACHE.mkdir(parents=True, exist_ok=True)
        existing = {path.name for path in CACHE.glob("*.json")}
        copied = 0
        for path in RAW.glob("*.json"):
            try:
                meta = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            url = meta.get("request_url")
            if not url or meta.get("http_status") != 200:
                continue
            cache_path = self.cache_path(meta.get("endpoint") or "response", url)
            if cache_path.name in existing:
                continue
            self.write_json(cache_path, meta)
            existing.add(cache_path.name)
            copied += 1
        return copied

    def load_cache(self):
        """Index cached responses by URL. Bodies are read lazily on hits."""
        self.cache = {}
        if not CACHE.is_dir():
            return
        for path in CACHE.glob("*.json"):
            try:
                meta = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            url = meta.get("request_url")
            if url and meta.get("http_status") == 200:
                self.cache[url] = str(path)

    def save(self, external_id, kind, url, status, body):
        saved = self.saved_urls.get(url)
        if saved:
            return saved
        self.seq += 1
        digest = hashlib.sha1(url.encode()).hexdigest()[:8]
        safe = "".join(
            ch if ch.isalnum() or ch in "._-" else "_" for ch in str(external_id)
        )[:80]
        path = RAW / f"{self.seq:04d}_{kind}_{safe}_{digest}.json"
        payload = {
            "source": "spotify",
            "external_id": external_id,
            "fetch_date": utc_now(),
            "endpoint": kind,
            "request_url": url,
            "http_status": status,
            "body": body,
        }
        self.write_json(path, payload)
        if status == 200:
            self.write_json(self.cache_path(kind, url), payload)
        self.saved_urls[url] = str(path)
        return str(path)

    def http_get(self, url):
        self.ensure_token()
        wait = MIN_INTERVAL - (time.time() - self.last_request)
        if wait > 0:
            time.sleep(wait)
        req = urllib.request.Request(
            url, headers={"Authorization": f"Bearer {self.token}"}
        )
        try:
            with urllib.request.urlopen(req, timeout=40) as resp:
                raw = resp.read()
                status = resp.status
                headers = resp.headers
        except urllib.error.HTTPError as err:
            raw = err.read()
            status = err.code
            headers = err.headers
        finally:
            self.last_request = time.time()
        text = raw.decode("utf-8", errors="replace") if raw else ""
        try:
            body = json.loads(text) if text else None
        except json.JSONDecodeError:
            body = {"_non_json": text}
        return status, body, headers

    def abort_auth(self, kind, external_id, url, status, body):
        path = self.save(external_id, kind, url, status, body)
        self.errors.append(
            {"endpoint": kind, "external_id": external_id, "http_status": status, "file": path}
        )
        self.log(
            "error",
            endpoint=kind,
            external_id=external_id,
            request_url=url,
            http_status=status,
            detail="unauthorized",
            file=path,
        )
        self.stopped_reason = "STOP early: Spotify returned 401. Token missing or expired."
        self.log("stop", collected=len(self.collected), target=TARGET, detail=self.stopped_reason)
        self.write_report()
        sys.exit(1)

    def fetch(self, url, external_id, kind):
        cached_path = self.cache.get(url)
        if cached_path:
            try:
                meta = json.loads(Path(cached_path).read_text(encoding="utf-8"))
                body = meta.get("body")
            except (OSError, json.JSONDecodeError):
                self.cache.pop(url, None)
            else:
                path = self.save(external_id, kind, url, 200, body)
                self.log(
                    "cache_hit",
                    endpoint=kind,
                    external_id=external_id,
                    request_url=url,
                    source=cached_path,
                    file=path,
                )
                return 200, body, path
        delay = 1
        refreshed = False
        for _attempt in range(6):
            try:
                status, body, headers = self.http_get(url)
            except (urllib.error.URLError, TimeoutError, OSError) as err:
                self.log(
                    "error",
                    endpoint=kind,
                    external_id=external_id,
                    request_url=url,
                    detail=str(err),
                )
                time.sleep(delay)
                delay = min(delay * 2, 30)
                continue
            if status == 429:
                retry = headers.get("Retry-After") if headers else None
                try:
                    pause = float(retry) if retry else delay
                except ValueError:
                    pause = delay
                self.log(
                    "error",
                    endpoint=kind,
                    external_id=external_id,
                    request_url=url,
                    http_status=429,
                    detail=f"rate limit, sleep {pause}",
                )
                time.sleep(max(pause, 1))
                delay = min(max(pause, delay) * 2, 60)
                continue
            if status >= 500:
                self.log(
                    "error",
                    endpoint=kind,
                    external_id=external_id,
                    request_url=url,
                    http_status=status,
                    detail=f"server error, sleep {delay}",
                )
                time.sleep(delay)
                delay = min(delay * 2, 30)
                continue
            if status == 401 and not self.static_token and not refreshed:
                self.refresh_token()
                refreshed = True
                continue
            if status == 401:
                self.abort_auth(kind, external_id, url, status, body)
            path = self.save(external_id, kind, url, status, body)
            if status == 200:
                self.cache[url] = (status, body, path)
            else:
                self.errors.append(
                    {
                        "endpoint": kind,
                        "external_id": external_id,
                        "http_status": status,
                        "file": path,
                    }
                )
                self.log(
                    "error",
                    endpoint=kind,
                    external_id=external_id,
                    request_url=url,
                    http_status=status,
                    detail=body,
                    file=path,
                )
            return status, body, path
        self.errors.append(
            {"endpoint": kind, "external_id": external_id, "detail": "gave up after retries"}
        )
        self.log(
            "error",
            endpoint=kind,
            external_id=external_id,
            request_url=url,
            detail="gave up after retries",
        )
        return 0, None, None

    def fetch_pages(self, url, external_id, kind):
        pages = []
        seen = set()
        while url and url not in seen:
            seen.add(url)
            status, body, path = self.fetch(url, external_id, kind)
            pages.append((status, body, path))
            if status != 200 or not isinstance(body, dict):
                break
            url = body.get("next")
        return pages

    def page_items(self, pages):
        items = []
        for status, body, _path in pages:
            if status == 200 and isinstance(body, dict):
                items.extend(body.get("items") or [])
        return items

    def search_artist(self, name):
        url = f"{API}/search?{urllib.parse.urlencode({'q': name, 'type': 'artist'})}"
        want = name.casefold()
        seen = set()
        pages = 0
        while url and url not in seen and pages < 3:
            seen.add(url)
            status, body, _path = self.fetch(url, name, "search")
            pages += 1
            if status != 200 or not isinstance(body, dict):
                return None
            artists = ((body.get("artists") or {}).get("items")) or []
            if pages == 1 and not artists:
                self.empty.append({"endpoint": "search", "external_id": name})
                self.log("empty", endpoint="search", external_id=name, detail="no artists")
            for artist in artists:
                if (artist.get("name") or "").casefold() == want and artist.get("id"):
                    self.log(
                        "search_hit",
                        external_id=name,
                        artist_id=artist["id"],
                        matched_name=artist.get("name"),
                    )
                    return artist["id"]
            url = (body.get("artists") or {}).get("next")
        self.errors.append(
            {"endpoint": "search", "external_id": name, "detail": "no exact name match"}
        )
        self.log("error", endpoint="search", external_id=name, detail="no exact name match")
        return None

    def enqueue(self, artist_id, via):
        if not artist_id or artist_id in self.seen_ids or artist_id in self.queued_ids:
            return
        self.queue.append(("id", artist_id, via))
        self.queued_ids.add(artist_id)

    def add_link(self, kind, from_id, to_id, **extra):
        if not to_id or to_id == from_id:
            return
        self.link_observations += 1
        self.unique_links.add((kind, from_id, to_id))
        self.log("link", kind=kind, from_id=from_id, to_id=to_id, **extra)
        self.enqueue(to_id, f"{kind}:{from_id}")

    def fetch_albums(self, artist_id):
        """At most ALBUM_TARGET albums, ALBUM_PAGE_SIZE per API call.

        limit=10 is the documented maximum for this endpoint. Pages are
        requested with an explicit offset; Spotify may return a short page
        while `next` still exists, so we keep advancing the offset until
        ALBUM_TARGET albums are collected, `next` ends or `total` is reached.
        """
        albums = []
        pages = []
        offset = 0
        total = None
        calls = 0
        max_calls = 10  # safety net against a broken `next` chain
        while (
            len(albums) < ALBUM_TARGET
            and calls < max_calls
            and (total is None or offset < total)
        ):
            url = (
                f"{API}/artists/{artist_id}/albums"
                f"?limit={ALBUM_PAGE_SIZE}&offset={offset}"
            )
            status, body, path = self.fetch(url, artist_id, "albums")
            if (
                status == 400
                and isinstance(body, dict)
                and "market" in json.dumps(body, ensure_ascii=False).lower()
            ):
                status, body, path = self.fetch(url + "&market=RU", artist_id, "albums")
            pages.append((status, body, path))
            calls += 1
            if status != 200 or not isinstance(body, dict):
                break
            items = body.get("items") or []
            albums.extend(items)
            total = body.get("total")
            if not items or not body.get("next"):
                break
            offset += ALBUM_PAGE_SIZE
        return albums[:ALBUM_TARGET], pages

    def collect_one(self, artist_id, origin):
        status, artist, path = self.fetch(f"{API}/artists/{artist_id}", artist_id, "artist")
        if status != 200 or not isinstance(artist, dict) or not artist.get("id"):
            return False
        name = artist.get("name")
        genres = artist.get("genres") if isinstance(artist.get("genres"), list) else []
        if not genres:
            self.empty.append({"endpoint": "artist.genres", "external_id": artist_id})
            self.log("empty", endpoint="artist.genres", external_id=artist_id, detail="genres empty")
        followers = None
        if isinstance(artist.get("followers"), dict):
            followers = artist["followers"].get("total")
        images = artist.get("images") or []
        image_url = images[0].get("url") if images and isinstance(images[0], dict) else None
        external = (artist.get("external_urls") or {}).get("spotify") if isinstance(artist.get("external_urls"), dict) else None

        albums, album_pages = self.fetch_albums(artist_id)
        if album_pages and album_pages[0][0] == 200 and not albums:
            self.empty.append({"endpoint": "albums", "external_id": artist_id})
            self.log("empty", endpoint="albums", external_id=artist_id, detail="no albums")
        print(f"  {name}: {len(albums)} albums", flush=True)

        for album in albums:
            if not isinstance(album, dict) or not album.get("id"):
                continue
            album_id = album["id"]
            album_artist_ids = {
                person.get("id")
                for person in (album.get("artists") or [])
                if isinstance(person, dict) and person.get("id")
            }
            track_url = f"{API}/albums/{album_id}/tracks?limit=50"
            track_pages = self.fetch_pages(track_url, album_id, "album-tracks")
            if track_pages and track_pages[0][0] == 400:
                blob = json.dumps(track_pages[0][1], ensure_ascii=False).lower()
                if "market" in blob:
                    track_pages = self.fetch_pages(track_url + "&market=RU", album_id, "album-tracks")
            tracks = self.page_items(track_pages)
            if track_pages and track_pages[0][0] == 200 and not tracks:
                self.empty.append({"endpoint": "album-tracks", "external_id": album_id})
                self.log("empty", endpoint="album-tracks", external_id=album_id, detail="no tracks")
            for track in tracks:
                if not isinstance(track, dict):
                    continue
                people = [
                    person
                    for person in (track.get("artists") or [])
                    if isinstance(person, dict) and person.get("id")
                ]
                people_ids = {person["id"] for person in people}
                if artist_id not in album_artist_ids and artist_id not in people_ids:
                    continue
                for person in people:
                    self.add_link(
                        "collaboration",
                        artist_id,
                        person["id"],
                        to_name=person.get("name"),
                        track_id=track.get("id"),
                        track_name=track.get("name"),
                        album_id=album_id,
                    )

        collab_count = sum(
            1 for kind, src, _dst in self.unique_links if kind == "collaboration" and src == artist_id
        )
        self.collected.append(
            {
                "id": artist_id,
                "name": name,
                "origin": origin,
                "genres": genres,
                "popularity": artist.get("popularity"),
                "external_urls": external,
                "followers": followers,
                "images": image_url,
                "href": artist.get("href"),
                "uri": artist.get("uri"),
                "collaboration_count": collab_count,
                "file": path,
            }
        )
        self.log(
            "processed",
            artist_id=artist_id,
            name=name,
            origin=origin,
            index=len(self.collected),
            genres=genres,
            popularity=artist.get("popularity"),
            followers=followers,
            external_url=external,
            collaboration_count=collab_count,
            file=path,
        )
        print(f"collected {len(self.collected)}/{TARGET}: {name} ({artist_id})", flush=True)
        return True

    def write_report(self):
        n = len(self.collected)
        fields = [
            "name",
            "id",
            "genres",
            "popularity",
            "external_urls",
            "followers",
            "images",
            "href",
            "uri",
        ]
        collab = sum(1 for kind, _src, _dst in self.unique_links if kind == "collaboration")
        no_collab = sum(1 for artist in self.collected if artist["collaboration_count"] == 0)
        lines = [
            self.stopped_reason or "STOP: not finished",
            f"Artists collected: {n}",
            f"Unique artist-to-artist links: {len(self.unique_links)}",
            f"  collaboration: {collab}",
            f"Link observations (each track credit, not deduplicated): {self.link_observations}",
            "Field fill:",
        ]
        for key in fields:
            count = sum(1 for artist in self.collected if filled(artist.get(key)))
            lines.append(f"  {key}: {count}/{n}")
        lines.append("Gaps:")
        lines.append(
            "  Related artists are forbidden and are not requested "
            "(GET /v1/artists/{id}/related-artists is unused)."
        )
        lines.append(
            "  No shared-tracks endpoint in the command file. "
            "Collaboration links are artists[] on GET /v1/albums/{id}/tracks."
        )
        lines.append(f"  Artists with no collaboration links: {no_collab}")
        lines.append(f"  Error count: {len(self.errors)}")
        lines.append(f"  Empty count: {len(self.empty)}")
        summary = {}
        for err in self.errors:
            label = f"{err.get('endpoint')} {err.get('http_status', err.get('detail'))}"
            summary[label] = summary.get(label, 0) + 1
        for label, count in sorted(summary.items(), key=lambda item: -item[1]):
            lines.append(f"  error {label}: {count}")
        empty_summary = {}
        for item in self.empty:
            empty_summary[item.get("endpoint")] = empty_summary.get(item.get("endpoint"), 0) + 1
        for label, count in sorted(empty_summary.items(), key=lambda item: -item[1]):
            lines.append(f"  empty {label}: {count}")
        lines.append("Artists:")
        for index, artist in enumerate(self.collected, 1):
            genre_txt = ", ".join(artist["genres"]) if artist["genres"] else "(no genres)"
            lines.append(
                f"  {index}. {artist['name']} | {artist['id']} | pop {artist['popularity']} | "
                f"collab {artist['collaboration_count']} | "
                f"{genre_txt} | via {artist['origin']}"
            )
        lines.append(f"Queued but not fetched: {len(self.queue)}")
        text = "\n".join(lines) + "\n"
        REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
        REPORT_PATH.write_text(text, encoding="utf-8")
        print(text, flush=True)

    def run(self, seeds):
        RAW.mkdir(parents=True, exist_ok=True)
        CACHE.mkdir(parents=True, exist_ok=True)
        migrated = self.sync_cache_from_raw()
        removed = self.clear_raw()
        self.load_cache()
        print(
            f"Cleared {RAW}: {removed} entries removed; "
            f"cached responses: {len(self.cache)}"
            + (f" (migrated {migrated} from raw)" if migrated else ""),
            flush=True,
        )
        nums = []
        for cached in RAW.glob("*.json"):
            head = cached.name.split("_", 1)[0]
            if head.isdigit():
                nums.append(int(head))
        self.seq = max(nums, default=0)
        self.log_fh = LOG_PATH.open("w", encoding="utf-8")
        try:
            self.auth()
            for name in seeds:
                self.queue.append(("name", name, "seed"))
            while self.queue and len(self.collected) < TARGET:
                kind, value, origin = self.queue.pop(0)
                if kind == "id":
                    self.queued_ids.discard(value)
                if kind == "name" and looks_like_spotify_id(value):
                    artist_id = value
                    origin = f"seed:{value}"
                elif kind == "name":
                    artist_id = self.search_artist(value)
                    if not artist_id:
                        continue
                    origin = f"seed:{value}"
                else:
                    artist_id = value
                if artist_id in self.seen_ids:
                    self.log("skip", artist_id=artist_id, detail="already collected", origin=origin)
                    continue
                if len(self.collected) >= TARGET:
                    break
                self.seen_ids.add(artist_id)
                self.collect_one(artist_id, origin)
            if len(self.collected) >= TARGET:
                self.stopped_reason = (
                    f"STOP at exactly {TARGET} artists. "
                    f"No further artist was fetched. {len(self.queue)} ids remained queued."
                )
            else:
                self.stopped_reason = (
                    f"STOP early: queue exhausted at {len(self.collected)} artists "
                    f"(target was {TARGET})."
                )
            self.log(
                "stop",
                collected=len(self.collected),
                target=TARGET,
                detail=self.stopped_reason,
                queued_left=len(self.queue),
            )
            self.write_report()
        
        except KeyboardInterrupt:
            self.stopped_reason = f"INTERRUPTED at {len(self.collected)} artists"
            self.write_report()
            raise
        finally:
            if self.log_fh:
                self.log_fh.close()


def main():
    load_dotenv(ROOT / ".env")
    seeds_path = sys.argv[1] if len(sys.argv) > 1 else "/Users/a1/Desktop/artists.txt"
    seeds = load_seeds(seeds_path)
    if not seeds:
        sys.exit(f"No seeds in {seeds_path}")
    print(f"Seeds ({len(seeds)}): {', '.join(seeds)}", flush=True)
    Collector().run(seeds)


if __name__ == "__main__":
    main()
