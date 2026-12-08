import type { Graph, Repository, SearchResult } from "@/lib/api";
import SearchPanel from "./SearchPanel";
import styles from "./Sidebar.module.css";

interface SidebarProps {
  repo: Repository | null;
  graph: Graph | null;
  onSearchSelect: (result: SearchResult) => void;
}

/** Left sidebar: repo summary, search, and a placeholder for Ask (not built yet). */
export default function Sidebar({ repo, graph, onSearchSelect }: SidebarProps) {
  return (
    <aside className={styles.sidebar}>
      {repo && graph && (
        <section className={styles.summary}>
          <a className={styles.repoName} href={repo.github_url} target="_blank" rel="noreferrer">
            {repo.owner}/{repo.name}
          </a>
          <code className={styles.commit} title={repo.commit_hash}>
            {repo.commit_hash.slice(0, 7)}
          </code>
          <p className={styles.stats}>
            {graph.nodes.length} files · {graph.edges.length} imports
          </p>
        </section>
      )}

      {repo && graph ? (
        <SearchPanel key={repo.id} repositoryId={repo.id} onSelect={onSearchSelect} />
      ) : (
        <section className={styles.placeholder}>
          <h3 className={styles.heading}>Search</h3>
          <input className={styles.input} type="search" placeholder="Analyze a repository to search" disabled />
        </section>
      )}

      <section className={styles.placeholder}>
        <h3 className={styles.heading}>Ask about this codebase (coming soon)</h3>
        <textarea className={styles.input} rows={4} placeholder="How does token signing work?" disabled />
        <button className={styles.button} disabled>
          Ask
        </button>
      </section>
    </aside>
  );
}
