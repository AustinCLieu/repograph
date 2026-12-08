"use client";

import { useEffect, useState } from "react";
import { type SearchResponse, type SearchResult, searchRepository } from "@/lib/api";
import styles from "./SearchPanel.module.css";

export const SEARCH_DEBOUNCE_MS = 250;

type SearchState =
  | { status: "loading"; query: string }
  | { status: "done"; query: string; response: SearchResponse }
  | { status: "error"; query: string; message: string };

interface SearchPanelProps {
  repositoryId: number;
  onSelect: (result: SearchResult) => void;
}

const BADGE: Record<SearchResult["kind"], string> = { file: "file", class: "class", function: "def" };

/**
 * Debounced search over the repository's files, classes, and functions.
 * Remount (via `key`) when the repository changes so old results are dropped.
 */
export default function SearchPanel({ repositoryId, onSelect }: SearchPanelProps) {
  const [query, setQuery] = useState("");
  const [state, setState] = useState<SearchState | null>(null);
  const [activeId, setActiveId] = useState<number | null>(null);
  const trimmed = query.trim();

  useEffect(() => {
    if (!trimmed) return;
    const controller = new AbortController();
    const timer = setTimeout(async () => {
      setState({ status: "loading", query: trimmed });
      try {
        const response = await searchRepository(repositoryId, trimmed, controller.signal);
        if (!controller.signal.aborted) setState({ status: "done", query: trimmed, response });
      } catch (err) {
        if (controller.signal.aborted) return; // superseded by a newer query
        const message = err instanceof Error ? err.message : "Search failed.";
        setState({ status: "error", query: trimmed, message });
      }
    }, SEARCH_DEBOUNCE_MS);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [repositoryId, trimmed]);

  // Only show state for the query currently in the box; anything else is stale or still debouncing.
  const current = trimmed && state?.query === trimmed ? state : null;

  function select(result: SearchResult) {
    setActiveId(result.id);
    onSelect(result);
  }

  return (
    <section className={styles.panel} aria-label="Search">
      <h3 className={styles.heading}>Search</h3>
      <input
        className={styles.input}
        type="search"
        placeholder="Find files, classes, functions"
        aria-label="Search files, classes, and functions"
        value={query}
        onChange={(e) => setQuery(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Escape") setQuery("");
        }}
        maxLength={200}
        spellCheck={false}
        autoComplete="off"
      />

      {!trimmed ? (
        <p className={styles.hint}>Match by name, path, or Class.method.</p>
      ) : current === null || current.status === "loading" ? (
        <p className={styles.hint} role="status">
          Searching…
        </p>
      ) : current.status === "error" ? (
        <p className={styles.error} role="alert">
          {current.message}
        </p>
      ) : current.response.results.length === 0 ? (
        <p className={styles.hint} role="status">
          No matches for “{current.query}”.
        </p>
      ) : (
        <>
          <ul className={styles.results} aria-label="Search results">
            {current.response.results.map((r) => (
              <li key={r.id}>
                <button
                  type="button"
                  className={`${styles.result} ${r.id === activeId ? styles.active : ""}`}
                  onClick={() => select(r)}
                  title={r.kind === "file" ? r.path : `${r.path}:${r.start_line}-${r.end_line}`}
                >
                  <span className={`${styles.badge} ${styles[r.kind]}`}>{BADGE[r.kind]}</span>
                  <span className={styles.text}>
                    <code className={styles.name}>{r.name}</code>
                    <span className={styles.location}>
                      {r.kind === "file" ? r.path : `${r.path}:${r.start_line}`}
                    </span>
                  </span>
                </button>
              </li>
            ))}
          </ul>
          {current.response.truncated && (
            <p className={styles.hint}>
              Showing the first {current.response.results.length} matches. Refine your search to see more.
            </p>
          )}
        </>
      )}
    </section>
  );
}
