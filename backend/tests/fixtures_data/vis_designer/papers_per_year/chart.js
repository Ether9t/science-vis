
// Set up dimensions and margins
const margin = { top: 40, right: 30, bottom: 50, left: 70 };
const chartWidth = width - margin.left - margin.right;
const chartHeight = height - margin.top - margin.bottom;

// Create SVG
const svg = d3.select(el).append('svg')
  .attr('width', width)
  .attr('height', height);

// Create main group for chart
const g = svg.append('g')
  .attr('transform', `translate(${margin.left},${margin.top})`);

// Set up scales
const xScale = d3.scaleLinear()
  .domain(d3.extent(data.rows, d => d.year))
  .range([0, chartWidth]);

const yScale = d3.scaleLinear()
  .domain([0, d3.max(data.rows, d => d.n)])
  .range([chartHeight, 0]);

// Create line generator
const line = d3.line()
  .x(d => xScale(d.year))
  .y(d => yScale(d.n));

// Add title
svg.append('text')
  .attr('x', width / 2)
  .attr('y', 25)
  .attr('text-anchor', 'middle')
  .attr('font-size', '18px')
  .attr('font-weight', 'bold')
  .text('UMN Papers Published Per Year (2000–2024)');

// Add subtitle with caveat
svg.append('text')
  .attr('x', width / 2)
  .attr('y', 42)
  .attr('text-anchor', 'middle')
  .attr('font-size', '12px')
  .attr('fill', '#666')
  .text('2022–2024 may reflect publication delays and incomplete data collection');

// Add X axis
g.append('g')
  .attr('transform', `translate(0,${chartHeight})`)
  .call(d3.axisBottom(xScale).tickFormat(d3.format('d')))
  .append('text')
  .attr('x', chartWidth / 2)
  .attr('y', 40)
  .attr('text-anchor', 'middle')
  .attr('fill', 'black')
  .attr('font-size', '12px')
  .text('Year');

// Add Y axis
g.append('g')
  .call(d3.axisLeft(yScale).tickFormat(d3.format(',')))
  .append('text')
  .attr('transform', 'rotate(-90)')
  .attr('x', -chartHeight / 2)
  .attr('y', -50)
  .attr('text-anchor', 'middle')
  .attr('fill', 'black')
  .attr('font-size', '12px')
  .text('Number of Papers');

// Add line path
g.append('path')
  .datum(data.rows)
  .attr('fill', 'none')
  .attr('stroke', '#0072B2')
  .attr('stroke-width', 2)
  .attr('d', line);

// Add circles for each data point
const circles = g.selectAll('circle')
  .data(data.rows)
  .join('circle')
  .attr('cx', d => xScale(d.year))
  .attr('cy', d => yScale(d.n))
  .attr('r', 3)
  .attr('fill', '#0072B2')
  .attr('opacity', 0.7);

// Add tooltip on hover
const tooltip = d3.select(el).append('div')
  .style('position', 'absolute')
  .style('background-color', 'white')
  .style('border', '1px solid #999')
  .style('border-radius', '4px')
  .style('padding', '8px')
  .style('font-size', '12px')
  .style('pointer-events', 'none')
  .style('opacity', 0)
  .style('z-index', 10);

circles
  .on('mouseover', function(event, d) {
    d3.select(this)
      .attr('r', 5)
      .attr('opacity', 1);
    
    tooltip
      .style('opacity', 1)
      .style('left', (event.pageX - el.getBoundingClientRect().left + 10) + 'px')
      .style('top', (event.pageY - el.getBoundingClientRect().top - 10) + 'px')
      .html(`<strong>Year:</strong> ${d.year}<br/><strong>Papers:</strong> ${d3.format(',')(d.n)}`);
  })
  .on('mouseout', function() {
    d3.select(this)
      .attr('r', 3)
      .attr('opacity', 0.7);
    
    tooltip.style('opacity', 0);
  });
