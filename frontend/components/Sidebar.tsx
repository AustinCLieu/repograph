import type { Graph, Repository, SearchResult, SourceReference } from "@/lib/api";
import AskPanel from "./AskPanel";
import SearchPanel from "./SearchPanel";
import styles from "./Sidebar.module.css";

interface SidebarProps {
  repo: Repository | null;
  graph: Graph | null;
  onSearchSelect: (result: SearchResult) => void;
  onSourceSelect: (source: SourceReference) => void;
}

/** Left sidebar: repo summary, search, and Ask. */
export default function Sidebar({ repo, graph, onSearchSelect, onSourceSelect }: SidebarProps) {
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
        <SearchPanel key={`search-${repo.id}`} repositoryId={repo.id} onSelect={onSearchSelect} />
      ) : (
        <section className={styles.placeholder}>
          <h3 className={styles.heading}>Search</h3>
          <input className={styles.input} type="search" placeholder="Analyze a repository to search" disabled />
        </section>
      )}

      {repo && graph ? (
        <AskPanel key={`ask-${repo.id}`} repositoryId={repo.id} onSelectSource={onSourceSelect} />
      ) : (
        <section className={styles.placeholder}>
          <h3 className={styles.heading}>Ask about this codebase</h3>
          <textarea className={styles.input} rows={3} placeholder="Analyze a repository to ask questions" disabled />
        </section>
      )}
    </aside>
  );
}
