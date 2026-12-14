// Backend отдаёт всё одним эндпоинтом: GET /api/graph -> {nodes, edges}.
// Fallback на статические файлы, если открываете через http.server из корня.
const API_BASE = window.SOUNDSMAP_API || '/api';

async function fetchGraphFromApi() {
  const res = await fetch(`${API_BASE}/graph`);
  if (!res.ok) throw new Error(`GET ${API_BASE}/graph -> ${res.status}`);
  const body = await res.json();
  return { nodes: body.nodes || [], edges: body.edges || [] };
}

async function fetchGraphFromStatic() {
  const base = window.SOUNDSMAP_STATIC || '/data/graph';
  const [n, e] = await Promise.all([
    fetch(`${base}/nodes.json`),
    fetch(`${base}/edges.json`),
  ]);
  if (!n.ok || !e.ok) throw new Error('static graph files not found');
  return { nodes: await n.json(), edges: await e.json() };
}

async function loadGraphData() {
  let raw;
  try {
    raw = await fetchGraphFromApi();
  } catch (err) {
    console.warn('API недоступен, пробуем статику:', err.message);
    raw = await fetchGraphFromStatic();
  }

  const nodeMap = new Map();
  for (const n of raw.nodes) {
    if (!n || !n.id) continue;
    nodeMap.set(n.id, {
      ...n,
      id: n.id,
      // Нормализованная подпись: name может быть null (реальный кейс в nodes.json)
      label: n.name || n.id,
      total_collabs: n.total_collabs ?? 0,
      genres: Array.isArray(n.genres) ? n.genres : [],
    });
  }

  const links = [];
  raw.edges.forEach((e, i) => {
    if (!nodeMap.has(e.source) || !nodeMap.has(e.target)) return;
    links.push({
      ...e,
      id: `e${i}`,
      source: e.source,   // d3 заменит на объект при forceLink
      target: e.target,
      collab_count: e.collab_count ?? 1,
      weight: typeof e.weight === 'number' ? e.weight : 0,
      track_ids: Array.isArray(e.track_ids) ? e.track_ids : [],
    });
  });

  return { nodes: [...nodeMap.values()], links };
}