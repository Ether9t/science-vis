
// Set up dimensions with proper padding for safety
const margin = { top: 60, right: 20, bottom: 70, left: 20 };
const innerWidth = width - margin.left - margin.right;
const innerHeight = height - margin.top - margin.bottom;

// Create SVG
const svg = d3.select(el).append('svg')
  .attr('width', width)
  .attr('height', height);

// Add title and subtitle
svg.append('text')
  .attr('x', width / 2)
  .attr('y', 25)
  .attr('text-anchor', 'middle')
  .attr('class', 'title')
  .style('font-size', '16px')
  .style('font-weight', 'bold')
  .text('UMN CS Papers Citation Network (2015+, 100+ citations each)');

svg.append('text')
  .attr('x', width / 2)
  .attr('y', 42)
  .attr('text-anchor', 'middle')
  .attr('class', 'subtitle')
  .style('font-size', '11px')
  .style('fill', '#666')
  .text('329 papers, 159 internal citations. Filtered to papers with 100+ citations.');

// Create clipping path for the network area
svg.append('defs').append('clipPath')
  .attr('id', 'clip')
  .append('rect')
  .attr('x', margin.left)
  .attr('y', margin.top)
  .attr('width', innerWidth)
  .attr('height', innerHeight);

// Create main group
const g = svg.append('g')
  .attr('transform', `translate(${margin.left},${margin.top})`)
  .attr('clip-path', 'url(#clip)');

// Create tooltip
const tooltip = d3.select(el).append('div')
  .style('position', 'absolute')
  .style('background', '#fff')
  .style('border', '1px solid #999')
  .style('border-radius', '4px')
  .style('padding', '8px')
  .style('font-size', '12px')
  .style('pointer-events', 'none')
  .style('opacity', 0)
  .style('z-index', 1000);

// Create citation count scale for node size
const citationExtent = d3.extent(data.nodes, d => d.citations);
const sizeScale = d3.scaleSqrt()
  .domain(citationExtent)
  .range([3, 16]);

// Color scale by year (sequential) - blue-ish, colorblind friendly
const yearExtent = d3.extent(data.nodes, d => d.year);
const colorScale = d3.scaleLinear()
  .domain(yearExtent)
  .range(['#E8E8E8', '#0072B2']);

// Initialize force simulation with strong damping for settlement
const simulation = d3.forceSimulation(data.nodes)
  .force('link', d3.forceLink(data.links)
    .id(d => d.id)
    .distance(35)
    .strength(0.5))
  .force('charge', d3.forceManyBody().strength(-60))
  .force('center', d3.forceCenter(innerWidth / 2, innerHeight / 2))
  .force('collide', d3.forceCollide(d => sizeScale(d.citations) + 1))
  .alphaDecay(0.025)
  .velocityDecay(0.6);

// Pre-warm simulation for faster settlement
for (let i = 0; i < 100; i++) simulation.tick();

// Draw links first (so they appear behind nodes)
const links = g.append('g')
  .attr('class', 'links')
  .selectAll('line')
  .data(data.links)
  .join('line')
  .attr('stroke', '#ccc')
  .attr('stroke-width', 1)
  .attr('opacity', 0.5);

// Draw nodes
const nodes = g.append('g')
  .attr('class', 'nodes')
  .selectAll('circle')
  .data(data.nodes, d => d.id)
  .join('circle')
  .attr('r', d => sizeScale(d.citations))
  .attr('fill', d => colorScale(d.year))
  .attr('stroke', '#333')
  .attr('stroke-width', 1)
  .attr('opacity', 0.8)
  .style('cursor', 'pointer');

// Add hover interactions with connection lookup
const connectionMap = new Map();
data.links.forEach(link => {
  if (!connectionMap.has(link.source)) connectionMap.set(link.source, []);
  if (!connectionMap.has(link.target)) connectionMap.set(link.target, []);
  connectionMap.get(link.source).push(link.target);
  connectionMap.get(link.target).push(link.source);
});

nodes.on('mouseenter', function(event, d) {
  d3.select(this)
    .attr('stroke-width', 2)
    .attr('stroke', '#000')
    .attr('opacity', 1);

  const connected = connectionMap.get(d.id) || [];
  
  // Highlight connected links
  links.attr('opacity', link => 
    (link.source.id === d.id || link.target.id === d.id) ? 0.9 : 0.1
  );
  
  // Dim unconnected nodes
  nodes.attr('opacity', node =>
    node.id === d.id || connected.includes(node.id) ? 1 : 0.15
  );

  // Show tooltip
  tooltip.style('opacity', 1)
    .html(`
      <strong>${d.label}</strong><br/>
      Year: ${d.year}<br/>
      Citations: ${d3.format(',')(d.citations)}
    `)
    .style('left', (event.pageX + 10) + 'px')
    .style('top', (event.pageY - 10) + 'px');
})
.on('mouseleave', function(event, d) {
  d3.select(this)
    .attr('stroke-width', 1)
    .attr('stroke', '#333')
    .attr('opacity', 0.8);

  // Reset all
  links.attr('opacity', 0.5);
  nodes.attr('opacity', 0.8);
  tooltip.style('opacity', 0);
});

// Update positions on simulation tick with strict boundary enforcement
simulation.on('tick', () => {
  links.each(d => {
    const sr = sizeScale(d.source.citations);
    const tr = sizeScale(d.target.citations);
    d.source.x = Math.max(sr + 2, Math.min(innerWidth - sr - 2, d.source.x));
    d.source.y = Math.max(sr + 2, Math.min(innerHeight - sr - 2, d.source.y));
    d.target.x = Math.max(tr + 2, Math.min(innerWidth - tr - 2, d.target.x));
    d.target.y = Math.max(tr + 2, Math.min(innerHeight - tr - 2, d.target.y));
  });

  links
    .attr('x1', d => d.source.x)
    .attr('y1', d => d.source.y)
    .attr('x2', d => d.target.x)
    .attr('y2', d => d.target.y);

  nodes.each(d => {
    const r = sizeScale(d.citations);
    d.x = Math.max(r + 2, Math.min(innerWidth - r - 2, d.x));
    d.y = Math.max(r + 2, Math.min(innerHeight - r - 2, d.y));
  })
  .attr('cx', d => d.x)
  .attr('cy', d => d.y);
});

// Add legend outside clipping area
const legendGroup = svg.append('g')
  .attr('transform', `translate(${margin.left}, ${height - 25})`);

legendGroup.append('text')
  .attr('x', 0)
  .attr('y', 0)
  .style('font-size', '11px')
  .style('font-weight', 'bold')
  .text('Node size = citation count | ');

legendGroup.append('text')
  .attr('x', 165)
  .attr('y', 0)
  .style('font-size', '11px')
  .text('Color = year (');

// Color gradient legend
const colorLegendX = 285;
const colorLegendY = -8;

legendGroup.append('rect')
  .attr('x', colorLegendX)
  .attr('y', colorLegendY)
  .attr('width', 80)
  .attr('height', 12)
  .style('fill', 'url(#colorGradient)')
  .style('stroke', '#999')
  .style('stroke-width', 0.5);

legendGroup.append('text')
  .attr('x', colorLegendX - 15)
  .attr('y', 0)
  .style('font-size', '10px')
  .text(yearExtent[0]);

legendGroup.append('text')
  .attr('x', colorLegendX + 85)
  .attr('y', 0)
  .style('font-size', '10px')
  .text(`${yearExtent[1]})`);

// Define gradient
const defs = svg.append('defs');
const gradient = defs.append('linearGradient')
  .attr('id', 'colorGradient')
  .attr('x1', '0%')
  .attr('x2', '100%');

gradient.append('stop')
  .attr('offset', '0%')
  .attr('stop-color', '#E8E8E8');

gradient.append('stop')
  .attr('offset', '100%')
  .attr('stop-color', '#0072B2');
