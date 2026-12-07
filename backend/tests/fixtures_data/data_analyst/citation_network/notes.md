# Known issues (reviewer notes, not agent output)

- **Sparse graph: 174 of 329 nodes have no links** (159 links in total). To meet the size
  limit, the agent kept papers with 100+ citations, which removed most citation paths between
  them. A force-directed layout will show about half the nodes unconnected.
- The data is correct for what the agent chose: every link is a real citation and every node
  is a 2015+ Computer Science paper (test check passed).
- Use: stress test for the Visualization agent (isolated nodes); an example of a weak
  reduction choice the Evaluator should question.
