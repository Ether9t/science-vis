
// Set up dimensions and margins
const margin = { top: 55, right: 20, bottom: 40, left: 20 };
const innerWidth = width - margin.left - margin.right;
const innerHeight = height - margin.top - margin.bottom;

// Create SVG container
const svg = d3.select(el).append('svg')
  .attr('width', width)
  .attr('height', height);

const g = svg.append('g')
  .attr('transform', `translate(${margin.left},${margin.top})`);

// Add title
svg.append('text')
  .attr('x', width / 2)
  .attr('y', 20)
  .attr('text-anchor', 'middle')
  .attr('font-size', '16px')
  .attr('font-weight', 'bold')
  .text('UMN Co-authorship Network (2022+)');

// Add subtitle
svg.append('text')
  .attr('x', width / 2)
  .attr('y', 38)
  .attr('text-anchor', 'middle')
  .attr('font-size', '11px')
  .attr('fill', '#666')
  .text('280 most-connected authors; positions show research clusters');

// Add caveat
svg.append('text')
  .attr('x', width / 2)
  .attr('y', height - 8)
  .attr('text-anchor', 'middle')
  .attr('font-size', '10px')
  .attr('fill', '#999')
  .text('Network filtered to top 280 authors by connectivity (originally 500 authors, 6,085 edges)');

// Create tooltip div
const tooltip = d3.select(el).append('div')
  .style('position', 'absolute')
  .style('background', '#fff')
  .style('border', '1px solid #999')
  .style('border-radius', '4px')
  .style('padding', '8px 12px')
  .style('font-size', '12px')
  .style('pointer-events', 'none')
  .style('opacity', 0)
  .style('z-index', 1000)
  .style('box-shadow', '0 2px 4px rgba(0,0,0,0.1)');

// Initialize nodes
data.nodes.forEach(d => {
  d.x = Math.random() * innerWidth;
  d.y = Math.random() * innerHeight;
});

// Create simulation
const simulation = d3.forceSimulation(data.nodes)
  .force('link', d3.forceLink(data.links)
    .id(d => d.id)
    .distance(d => 40 / Math.sqrt(d.weight))
    .strength(0.7))
  .force('charge', d3.forceManyBody().strength(-100))
  .force('center', d3.forceCenter(innerWidth / 2, innerHeight / 2).strength(0.2))
  .force('collision', d3.forceCollide().radius(d => Math.sqrt(d.size) * 1.3 + 2).strength(1))
  .force('bounds', () => {
    data.nodes.forEach(d => {
      const r = Math.sqrt(d.size) * 1.3 + 2;
      d.x = Math.max(r, Math.min(innerWidth - r, d.x));
      d.y = Math.max(r, Math.min(innerHeight - r, d.y));
    });
  })
  .alpha(0.8)
  .alphaDecay(0.025)
  .alphaMin(0.0001);

// Warm start
for (let i = 0; i < 100; i++) simulation.tick();

// Create links
const links = g.selectAll('line.link')
  .data(data.links)
  .join('line')
  .attr('class', 'link')
  .attr('stroke', '#999')
  .attr('stroke-opacity', 0.25)
  .attr('stroke-width', d => Math.sqrt(d.weight) * 0.4);

// Node scales
const nodeSize = d3.scaleLinear()
  .domain([72, 349])
  .range([4, 12]);

const colorScale = d3.scaleLinear()
  .domain([72, 349])
  .range([0, 1]);

// Create nodes
const nodes = g.selectAll('circle.node')
  .data(data.nodes)
  .join('circle')
  .attr('class', 'node')
  .attr('r', d => nodeSize(d.size))
  .attr('fill', d => d3.interpolateViridis(colorScale(d.size)))
  .attr('stroke', '#fff')
  .attr('stroke-width', 1.5)
  .attr('opacity', 0.85)
  .style('cursor', 'pointer');

// Neighbor map
const neighborMap = new Map();
data.nodes.forEach(node => {
  const neighbors = new Set();
  data.links.forEach(link => {
    if (link.source.id === node.id) neighbors.add(link.target.id);
    if (link.target.id === node.id) neighbors.add(link.source.id);
  });
  neighborMap.set(node.id, neighbors);
});

// Hover
nodes.on('mouseenter', function(event, d) {
  const neighbors = neighborMap.get(d.id);
  
  d3.select(this)
    .raise()
    .attr('stroke-width', 3)
    .attr('opacity', 1);

  links.attr('stroke-opacity', link => {
    return (link.source.id === d.id || link.target.id === d.id) ? 0.8 : 0.08;
  }).attr('stroke-width', link => {
    return (link.source.id === d.id || link.target.id === d.id) 
      ? Math.sqrt(link.weight) * 0.6 
      : Math.sqrt(link.weight) * 0.4;
  });

  nodes.attr('opacity', node => {
    if (node.id === d.id) return 1;
    return neighbors.has(node.id) ? 0.9 : 0.15;
  }).attr('stroke-width', node => {
    return node.id === d.id ? 3 : (neighbors.has(node.id) ? 2 : 1.5);
  });

  tooltip
    .style('opacity', 1)
    .html(`<strong>${d.label}</strong><br/>Collaborators: ${d3.format(',')<(d.size)}`);

  tooltip.style('left', (event.pageX - el.getBoundingClientRect().left + 10) + 'px')
    .style('top', (event.pageY - el.getBoundingClientRect().top - 10) + 'px');
})
.on('mouseleave', function() {
  d3.select(this)
    .attr('stroke-width', 1.5)
    .attr('opacity', 0.85);

  links
    .attr('stroke-opacity', 0.25)
    .attr('stroke-width', d => Math.sqrt(d.weight) * 0.4);
    
  nodes
    .attr('opacity', 0.85)
    .attr('stroke-width', 1.5);
    
  tooltip.style('opacity', 0);
});

// Update tick
simulation.on('tick', () => {
  links
    .attr('x1', d => d.source.x)
    .attr('y1', d => d.source.y)
    .attr('x2', d => d.target.x)
    .attr('y2', d => d.target.y);

  nodes
    .attr('cx', d => d.x)
    .attr('cy', d => d.y);
});

// Legend
const legendY = innerHeight - 20;
const legendX = 10;

g.append('text')
  .attr('x', legendX)
  .attr('y', legendY)
  .attr('font-size', '11px')
  .attr('font-weight', 'bold')
  .text('Node size = collaborators:');

[72, 210, 349].forEach((size, i) => {
  const x = legendX + 110 + i * 50;
  g.append('circle')
    .attr('cx', x)
    .attr('cy', legendY - 5)
    .attr('r', nodeSize(size))
    .attr('fill', d3.interpolateViridis(colorScale(size)))
    .attr('stroke', '#fff')
    .attr('stroke-width', 1);
  
  g.append('text')
    .attr('x', x + 12)
    .attr('y', legendY - 2)
    .attr('font-size', '10px')
    .text(size);
});
