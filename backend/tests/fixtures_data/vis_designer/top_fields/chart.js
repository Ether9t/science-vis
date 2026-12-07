
// Set up dimensions with more room for labels
const margin = { top: 60, right: 40, bottom: 180, left: 70 };
const chartWidth = width - margin.left - margin.right;
const chartHeight = height - margin.top - margin.bottom;

// Create SVG
const svg = d3.create("svg")
  .attr("width", width)
  .attr("height", height);

// Add title
svg.append("text")
  .attr("x", width / 2)
  .attr("y", 25)
  .attr("text-anchor", "middle")
  .attr("font-size", "18px")
  .attr("font-weight", "bold")
  .text("Top 10 Research Fields at UMN by Number of Papers");

// Add subtitle with caveat
svg.append("text")
  .attr("x", width / 2)
  .attr("y", 45)
  .attr("text-anchor", "middle")
  .attr("font-size", "12px")
  .attr("fill", "#666")
  .text("Each paper counted once by its primary topic's field");

// Create group for chart
const chart = svg.append("g")
  .attr("transform", `translate(${margin.left},${margin.top})`);

// Sort data by count descending
const sortedData = data.rows.slice().sort((a, b) => b.n - a.n);

// Create scales
const xScale = d3.scaleBand()
  .domain(sortedData.map(d => d.field))
  .range([0, chartWidth])
  .padding(0.2);

const yScale = d3.scaleLinear()
  .domain([0, d3.max(sortedData, d => d.n)])
  .range([chartHeight, 0]);

// Create color scale (single sequential)
const colorScale = d3.scaleLinear()
  .domain([0, sortedData.length - 1])
  .range(["#0072B2", "#56B4E9"]);

// Draw bars with data join
const bars = chart.selectAll("rect")
  .data(sortedData, d => d.field)
  .join("rect")
  .attr("x", d => xScale(d.field))
  .attr("y", d => yScale(d.n))
  .attr("width", xScale.bandwidth())
  .attr("height", d => chartHeight - yScale(d.n))
  .attr("fill", (d, i) => colorScale(i))
  .attr("opacity", 0.85);

// Add hover interaction with tooltip
bars.on("mouseenter", function(event, d) {
  d3.select(this)
    .attr("opacity", 1)
    .attr("stroke", "#000")
    .attr("stroke-width", 2);
  
  // Show tooltip
  const tooltip = chart.append("g")
    .attr("class", "tooltip-group");
  
  tooltip.append("text")
    .attr("class", "tooltip")
    .attr("x", xScale(d.field) + xScale.bandwidth() / 2)
    .attr("y", yScale(d.n) - 10)
    .attr("text-anchor", "middle")
    .attr("font-size", "12px")
    .attr("font-weight", "bold")
    .text(d3.format(",")(d.n));
})
.on("mouseleave", function(event, d) {
  d3.select(this)
    .attr("opacity", 0.85)
    .attr("stroke", "none");
  
  chart.selectAll(".tooltip-group").remove();
});

// Add Y-axis
const yAxis = d3.axisLeft(yScale)
  .tickFormat(d3.format(","));

chart.append("g")
  .call(yAxis);

// Add Y-axis label
chart.append("text")
  .attr("transform", "rotate(-90)")
  .attr("y", 0 - margin.left + 15)
  .attr("x", 0 - chartHeight / 2)
  .attr("text-anchor", "middle")
  .attr("font-size", "12px")
  .text("Number of Papers");

// Add X-axis
const xAxis = d3.axisBottom(xScale);

chart.append("g")
  .attr("transform", `translate(0,${chartHeight})`)
  .call(xAxis)
  .selectAll("text")
  .attr("transform", "rotate(-45)")
  .attr("text-anchor", "end")
  .attr("font-size", "10px")
  .style("max-width", "80px");

// Append to container
el.appendChild(svg.node());
