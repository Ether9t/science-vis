# Known issues (reviewer notes, not agent output)

- **Link weights are likely inflated.** One pair shares 1,451 papers in about five years,
  and the agent removed 191 self-loops. Both point to duplicate author rows (an author with
  two affiliations on one paper is listed twice), which would also double-count pairs.
- Papers with very large author lists were not excluded, although `description.md` says to
  filter on `papers.n_authors`. The network is dominated by large-collaboration authors.
- The structure is valid (280 nodes, 2,859 links, within limits, no dangling links or
  self-loops), so it works as input for building the Visualization agent.
- The "papers through 2027" caveat is correct: the dataset contains 2 papers dated 2027.
- To regenerate before the demo (after the SQL guidance is added to the prompt).
