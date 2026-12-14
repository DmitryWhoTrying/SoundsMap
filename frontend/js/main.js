(async function init() {
  const panel = document.getElementById('panel');
  const panelContent = document.getElementById('panelContent');
  const tooltip = document.getElementById('tooltip');
  const searchInput = document.getElementById('search');
  const minCollabInput = document.getElementById('minCollab');
  const resetBtn = document.getElementById('resetView');
  const closeBtn = document.getElementById('closePanel');

  let data, graph;

  try {
    data = await loadGraphData();
  } catch (err) {
    document.body.innerHTML =
      `<p style="padding:24px;color:#f66">Не удалось загрузить граф: ${err.message}</p>`;
    return;
  }

  const labelOf = (n) => n.label || n.name || n.id;

  graph = createGraph('#graph', data, {
    onNodeClick: showNode,
    onLinkClick: showLink,
    onHover: (d, event) => {
      tooltip.textContent = `${labelOf(d)}` +
        (d.total_collabs ? ` · ${d.total_collabs} коллаб.` : '');
      tooltip.classList.remove('hidden');
      tooltip.style.left = `${event.clientX + 12}px`;
      tooltip.style.top = `${event.clientY + 12}px`;
    },
    onMove: (event) => {
      tooltip.style.left = `${event.clientX + 12}px`;
      tooltip.style.top = `${event.clientY + 12}px`;
    },
    onLeave: () => tooltip.classList.add('hidden'),
  });

  function showNode(d) {
    const links = data.links.filter(
      (l) => l.source.id === d.id || l.target.id === d.id
    );
    const nodeIds = new Set([d.id]);
    const linkIds = new Set();

    const rows = links
      .sort((a, b) => (b.collab_count || 0) - (a.collab_count || 0))
      .map((l) => {
        const other = l.source.id === d.id ? l.target : l.source;
        nodeIds.add(other.id);
        linkIds.add(l.id);
        return `<li>
          <b>${labelOf(other)}</b> — коллаб.: ${l.collab_count},
          вес: ${l.weight.toFixed(3)}
        </li>`;
      }).join('');

    const meta = [];
    if (d.total_collabs) meta.push(`total_collabs: <b>${d.total_collabs}</b>`);
    if (d.genres?.length) meta.push(`жанры: ${d.genres.join(', ')}`);
    if (d.followers != null) meta.push(`followers: ${d.followers}`);
    if (d.popularity != null) meta.push(`popularity: ${d.popularity}`);
    if (d.external_url) {
      meta.push(`<a href="${d.external_url}" target="_blank" rel="noopener">Spotify ↗</a>`);
    }

    panelContent.innerHTML = `
      <h2>${labelOf(d)}</h2>
      <p class="muted">ID: ${d.id}</p>
      ${meta.length ? `<p class="meta">${meta.join(' · ')}</p>` : ''}
      <p>Связей: <b>${links.length}</b></p>
      <ul>${rows || '<li>Нет связей</li>'}</ul>
    `;
    panel.classList.remove('hidden');
    graph.highlight(nodeIds, linkIds);
  }

  function showLink(l) {
    const src = l.source.id ? l.source : data.nodes.find((n) => n.id === l.source);
    const tgt = l.target.id ? l.target : data.nodes.find((n) => n.id === l.target);
    panelContent.innerHTML = `
      <h2>${labelOf(src)} ↔ ${labelOf(tgt)}</h2>
      <p>Тип: ${l.type || 'collaboration'}</p>
      <p>Коллабораций: <b>${l.collab_count}</b></p>
      <p>Вес: ${l.weight.toFixed(3)}</p>
      <p>Треки (${l.track_ids.length}):</p>
      <ul>${l.track_ids.map((t) => `<li>${t}</li>`).join('')}</ul>
    `;
    panel.classList.remove('hidden');
    graph.highlight(new Set(), new Set([l.id]));
  }

  closeBtn.addEventListener('click', () => {
    panel.classList.add('hidden');
    graph.clearHighlight();
  });

  // Поиск по нормализованной подписи и по id (name бывает null)
  searchInput.addEventListener('input', () => {
    const q = searchInput.value.trim().toLowerCase();
    if (!q) { graph.clearHighlight(); return; }
    const found = data.nodes.find((n) =>
      labelOf(n).toLowerCase().includes(q) || n.id.toLowerCase() === q
    );
    if (found) {
      graph.highlight(new Set([found.id]), new Set());
      graph.zoomToNode(found.id);
    }
  });

  // Фильтр по min collab_count: скрываем рёбра и изолированные после фильтра узлы
  function applyMinCollab(min) {
    const visibleLinks = data.links.filter((l) => (l.collab_count || 1) >= min);
    const visibleIds = new Set();
    visibleLinks.forEach((l) => {
      const s = l.source.id || l.source;
      const t = l.target.id || l.target;
      visibleIds.add(s);
      visibleIds.add(t);
    });
    graph.link.style('display', (d) => ((d.collab_count || 1) < min ? 'none' : null));
    graph.node.style('display', (d) => (visibleIds.has(d.id) ? null : 'none'));
  }

  minCollabInput.addEventListener('change', () => {
    const min = Math.max(1, parseInt(minCollabInput.value, 10) || 1);
    applyMinCollab(min);
  });

  resetBtn.addEventListener('click', () => {
    graph.resetView();
    graph.clearHighlight();
    panel.classList.add('hidden');
    searchInput.value = '';
    minCollabInput.value = 1;
    applyMinCollab(1);
  });

  // Ресайз: обновляем и viewBox, и центр симуляции
  window.addEventListener('resize', () => graph.resize());
})();