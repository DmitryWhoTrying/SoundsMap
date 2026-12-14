const labelOf = (n) => n.label || n.name || n.id;

function createGraph(svgSelector, data, callbacks) {
  const svg = d3.select(svgSelector);
  let width = svg.node().clientWidth || 800;
  let height = svg.node().clientHeight || 600;

  svg.selectAll('*').remove();
  const root = svg.append('g');

  const zoom = d3.zoom()
    .scaleExtent([0.1, 8])
    .on('zoom', (event) => root.attr('transform', event.transform));
  svg.call(zoom);

  // Размер/цвет по total_collabs (готовое поле из nodes.json),
  // fallback — degree по рёбрам.
  const degree = new Map();
  data.links.forEach((l) => {
    degree.set(l.source, (degree.get(l.source) || 0) + 1);
    degree.set(l.target, (degree.get(l.target) || 0) + 1);
  });
  const sizeOf = (d) => d.total_collabs || degree.get(d.id) || 0;
  const maxSize = d3.max(data.nodes, sizeOf) || 1;

  const color = d3.scaleSequential(d3.interpolateViridis).domain([0, maxSize]);
  const radius = d3.scaleSqrt().domain([0, maxSize]).range([4, 22]);

  const link = root.append('g')
    .attr('class', 'links')
    .selectAll('line')
    .data(data.links)
    .join('line')
    .attr('class', 'link')
    .attr('stroke-width', (d) => Math.max(0.5, Math.sqrt(d.collab_count)))
    .on('click', (event, d) => callbacks.onLinkClick?.(d));

  const node = root.append('g')
    .attr('class', 'nodes')
    .selectAll('g')
    .data(data.nodes)
    .join('g')
    .attr('class', 'node')
    .call(d3.drag()
      .on('start', dragStarted)
      .on('drag', dragged)
      .on('end', dragEnded))
    .on('click', (event, d) => callbacks.onNodeClick?.(d))
    .on('mouseover', (event, d) => callbacks.onHover?.(d, event))
    .on('mousemove', (event) => callbacks.onMove?.(event))
    .on('mouseout', () => callbacks.onLeave?.());

  node.append('circle')
    .attr('r', (d) => radius(sizeOf(d)))
    .attr('fill', (d) => color(sizeOf(d)));

  node.append('text')
    .attr('dy', (d) => -radius(sizeOf(d)) - 4)
    .attr('text-anchor', 'middle')
    .text(labelOf);

  const simulation = d3.forceSimulation(data.nodes)
    .force('link', d3.forceLink(data.links).id((d) => d.id)
      .distance((d) => 50 + 40 / Math.max(1, d.collab_count))
      .strength((d) => Math.min(1, d.weight)))
    .force('charge', d3.forceManyBody().strength(-140))
    .force('center', d3.forceCenter(width / 2, height / 2))
    .force('collide', d3.forceCollide().radius((d) => radius(sizeOf(d)) + 6))
    .on('tick', () => {
      link
        .attr('x1', (d) => d.source.x)
        .attr('y1', (d) => d.source.y)
        .attr('x2', (d) => d.target.x)
        .attr('y2', (d) => d.target.y);
      node.attr('transform', (d) => `translate(${d.x},${d.y})`);
    });

  function dragStarted(event, d) {
    if (!event.active) simulation.alphaTarget(0.3).restart();
    d.fx = d.x; d.fy = d.y;
  }
  function dragged(event, d) { d.fx = event.x; d.fy = event.y; }
  function dragEnded(event, d) {
    if (!event.active) simulation.alphaTarget(0);
    d.fx = null; d.fy = null;
  }

  function resize() {
    width = svg.node().clientWidth || width;
    height = svg.node().clientHeight || height;
    svg.attr('viewBox', `0 0 ${width} ${height}`);
    simulation.force('center', d3.forceCenter(width / 2, height / 2));
    simulation.alpha(0.3).restart();
  }

  return {
    svg, root, simulation, node, link, zoom,
    resetView() {
      svg.transition().duration(500).call(zoom.transform, d3.zoomIdentity);
    },
    highlight(nodeIds, linkIds) {
      node.classed('highlight', (d) => nodeIds.has(d.id));
      link.classed('highlight', (d) => linkIds.has(d.id));
    },
    clearHighlight() {
      node.classed('highlight', false);
      link.classed('highlight', false);
    },
    zoomToNode(id) {
      const n = data.nodes.find((d) => d.id === id);
      if (!n) return;
      const t = d3.zoomIdentity
        .translate(width / 2 - n.x * 2, height / 2 - n.y * 2)
        .scale(2);
      svg.transition().duration(600).call(zoom.transform, t);
    },
    resize,
  };
}