#!/usr/bin/env python3
"""Build an artist collaboration graph from raw Spotify JSON.

Input:  data/raw/*.json  (as produced by collect_artists.py)
Output: data/graph/nodes.json
        data/graph/edges.json
        data/graph/graph_report.txt

Edge weight: cosine over collaboration profiles.
  w(A,B) = collab_count(A,B) / sqrt(total_collabs(A) * total_collabs(B))
  where total_collabs(X) = number of distinct tracks X appears on
  with at least one other artist.
"""

import json
import math
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent
RAW = ROOT / "data" / "raw"
OUT = ROOT / "data" / "graph"


def load_raw():
    records = []
    for path in sorted(RAW.glob("*.json")):
        try:
            records.append(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError) as err:
            print(f"skip {path.name}: {err}")
    return records


def collect_artists(records):
    """Artist metadata from 'artist' and 'search' endpoints."""
    artists = {}
    for rec in records:
        endpoint = rec.get("endpoint")
        body = rec.get("body")
        if not isinstance(body, dict):
            continue
        if endpoint == "artist" and body.get("id"):
            artists[body["id"]] = {
                "id": body["id"],
                "name": body.get("name"),
                "genres": body.get("genres") or [],
                "popularity": body.get("popularity"),
                "followers": (body.get("followers") or {}).get("total"),
                "external_url": (body.get("external_urls") or {}).get("spotify"),
            }
        elif endpoint == "search":
            for item in ((body.get("artists") or {}).get("items") or []):
                if item.get("id") and item["id"] not in artists:
                    artists[item["id"]] = {
                        "id": item["id"],
                        "name": item.get("name"),
                        "genres": item.get("genres") or [],
                        "popularity": item.get("popularity"),
                        "followers": (item.get("followers") or {}).get("total"),
                        "external_url": (item.get("external_urls") or {}).get("spotify"),
                    }
    return artists


def collect_tracks(records):
    """Map track_id -> {id, name, artist_ids:set}. Deduplicate by track id."""
    tracks = {}
    for rec in records:
        if rec.get("endpoint") != "album-tracks":
            continue
        body = rec.get("body")
        if not isinstance(body, dict):
            continue
        for item in (body.get("items") or []):
            if not isinstance(item, dict) or not item.get("id"):
                continue
            tid = item["id"]
            people = [
                p["id"] for p in (item.get("artists") or [])
                if isinstance(p, dict) and p.get("id")
            ]
            # Union across duplicate appearances (same track in several albums).
            if tid in tracks:
                tracks[tid]["artist_ids"].update(people)
            else:
                tracks[tid] = {
                    "id": tid,
                    "name": item.get("name"),
                    "artist_ids": set(people),
                }
    return tracks


def build_graph(artists, tracks):
    # total_collabs: distinct tracks where artist appears with >=2 unique artists.
    total_collabs = defaultdict(int)
    # collab_count: undirected pair -> number of distinct shared tracks.
    pair_tracks = defaultdict(set)

    for track in tracks.values():
        people = track["artist_ids"]
        if len(people) < 2:
            for pid in people:
                total_collabs[pid] += 0  # keep key present but no count
            continue
        for pid in people:
            total_collabs[pid] += 1
        people_sorted = sorted(people)
        for i in range(len(people_sorted)):
            for j in range(i + 1, len(people_sorted)):
                pair_tracks[(people_sorted[i], people_sorted[j])].add(track["id"])

    edges = []
    for (a, b), tids in pair_tracks.items():
        ca = total_collabs.get(a, 0)
        cb = total_collabs.get(b, 0)
        if ca == 0 or cb == 0:
            continue
        weight = len(tids) / math.sqrt(ca * cb)
        edges.append({
            "source": a,
            "target": b,
            "type": "collaboration",
            "collab_count": len(tids),
            "weight": round(weight, 6),
            "track_ids": sorted(tids),
        })

    # Ensure every artist from metadata is a node, even if isolated.
    node_ids = set(artists) | set(total_collabs)
    nodes = []
    for nid in node_ids:
        meta = artists.get(nid, {"id": nid, "name": None, "genres": []})
        nodes.append({
            "id": nid,
            "name": meta.get("name"),
            "genres": meta.get("genres") or [],
            "popularity": meta.get("popularity"),
            "followers": meta.get("followers"),
            "external_url": meta.get("external_url"),
            "total_collabs": total_collabs.get(nid, 0),
        })
    nodes.sort(key=lambda n: (-(n["total_collabs"] or 0), n["name"] or ""))
    edges.sort(key=lambda e: -e["weight"])
    return nodes, edges


def write_report(nodes, edges, tracks, path):
    lines = []
    lines.append(f"Nodes: {len(nodes)}")
    lines.append(f"Edges: {len(edges)}")
    lines.append(f"Unique tracks (deduplicated): {len(tracks)}")
    multi = sum(1 for t in tracks.values() if len(t["artist_ids"]) >= 2)
    lines.append(f"Tracks with >=2 artists: {multi}")
    isolated = [n for n in nodes if n["total_collabs"] == 0]
    lines.append(f"Isolated nodes: {len(isolated)}")
    if edges:
        weights = [e["weight"] for e in edges]
        lines.append(f"Weight min/mean/max: {min(weights):.4f} / "
                     f"{sum(weights)/len(weights):.4f} / {max(weights):.4f}")
        lines.append("Top 10 edges by weight:")
        for e in edges[:10]:
            a = next((n["name"] for n in nodes if n["id"] == e["source"]), e["source"])
            b = next((n["name"] for n in nodes if n["id"] == e["target"]), e["target"])
            lines.append(f"  {a} <-> {b} | w={e['weight']:.4f} | tracks={e['collab_count']}")
    no_genres = sum(1 for n in nodes if not n["genres"])
    lines.append(f"Nodes without genres: {no_genres}/{len(nodes)}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    records = load_raw()
    artists = collect_artists(records)
    tracks = collect_tracks(records)
    nodes, edges = build_graph(artists, tracks)
    (OUT / "nodes.json").write_text(
        json.dumps(nodes, ensure_ascii=False, indent=2), encoding="utf-8")
    (OUT / "edges.json").write_text(
        json.dumps(edges, ensure_ascii=False, indent=2), encoding="utf-8")
    write_report(nodes, edges, tracks, OUT / "graph_report.txt")


if __name__ == "__main__":
    main()