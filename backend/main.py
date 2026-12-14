#!/usr/bin/env python3
"""Minimal backend: serve graph JSON and static frontend.

Endpoints:
  GET /api/graph   -> {"nodes": [...], "edges": [...]}
  GET /api/health  -> {"status": "ok", "nodes": N, "edges": M}
  GET /            -> frontend/index.html (static)
"""

import json
from functools import lru_cache
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

ROOT = Path(__file__).resolve().parent.parent
GRAPH_DIR = ROOT / "data" / "graph"
FRONTEND_DIR = ROOT / "frontend"

NODES_PATH = GRAPH_DIR / "nodes.json"
EDGES_PATH = GRAPH_DIR / "edges.json"

app = FastAPI(title="Russian Rap Scene Graph", version="0.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # dev only; tighten in production
    allow_methods=["*"],
    allow_headers=["*"],
)


@lru_cache(maxsize=1)
def _load_graph_cached(mtime_nodes: float, mtime_edges: float):
    """Cache keyed by file mtimes, so edits reload without restart."""
    nodes = json.loads(NODES_PATH.read_text(encoding="utf-8"))
    edges = json.loads(EDGES_PATH.read_text(encoding="utf-8"))
    return {"nodes": nodes, "edges": edges}


def load_graph():
    if not NODES_PATH.is_file() or not EDGES_PATH.is_file():
        raise HTTPException(
            status_code=503,
            detail=f"Graph files not found in {GRAPH_DIR}. Run the graph builder first.",
        )
    return _load_graph_cached(
        NODES_PATH.stat().st_mtime,
        EDGES_PATH.stat().st_mtime,
    )


@app.get("/api/graph")
def get_graph():
    return load_graph()


@app.get("/api/health")
def health():
    graph = load_graph()
    return {
        "status": "ok",
        "nodes": len(graph["nodes"]),
        "edges": len(graph["edges"]),
    }


# Serve frontend if it exists. Must be registered last so /api/* wins.
if FRONTEND_DIR.is_dir():
    app.mount("/", StaticFiles(directory=FRONTEND_DIR, html=True), name="frontend")
else:
    @app.get("/")
    def no_frontend():
        return {
            "message": "Backend is running, but frontend/ directory is missing.",
            "api": "/api/graph",
        }