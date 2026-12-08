"use client";

import { useEffect, useRef, useState } from "react";
import DetailsPanel from "@/components/DetailsPanel";
import ImportForm from "@/components/ImportForm";
import Sidebar from "@/components/Sidebar";
import GraphView, { type FocusRequest } from "@/components/GraphView";
import {
  type Graph,
  type Repository,
  type SearchResult,
  type SourceReference,
  getGraph,
  getRepository,
  importRepository,
} from "@/lib/api";
import styles from "./page.module.css";

const POLL_INTERVAL_MS = 1500;

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

function errorMessage(err: unknown): string {
  return err instanceof Error ? err.message : "Something went wrong.";
}

export default function Home() {
  const [repo, setRepo] = useState<Repository | null>(null);
  const [graph, setGraph] = useState<Graph | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  // Symbol to highlight in the details panel when a class/function search result is chosen.
  const [highlightSymbolId, setHighlightSymbolId] = useState<number | null>(null);
  // Asks the graph to pan to a node; a new object each time so repeated clicks re-center.
  const [focus, setFocus] = useState<FocusRequest | null>(null);
  // Incremented on every submit/unmount so a stale polling loop stops itself.
  const runId = useRef(0);

  useEffect(() => {
    const runs = runId;
    return () => {
      runs.current++;
    };
  }, []);

  async function analyze(url: string) {
    const run = ++runId.current;
    const isStale = () => run !== runId.current;

    setBusy(true);
    setError(null);
    setRepo(null);
    setGraph(null);
    setSelectedId(null);
    setHighlightSymbolId(null);
    setFocus(null);

    try {
      const { id } = await importRepository(url);

      let current = await getRepository(id);
      while (!isStale() && (current.status === "pending" || current.status === "parsing")) {
        setRepo(current);
        await sleep(POLL_INTERVAL_MS);
        if (isStale()) return;
        current = await getRepository(id);
      }
      if (isStale()) return;
      setRepo(current);

      if (current.status === "failed") {
        setError(current.error ?? "Parsing failed.");
        return;
      }

      const g = await getGraph(id);
      if (isStale()) return;
      setGraph(g);
    } catch (err) {
      if (!isStale()) setError(errorMessage(err));
    } finally {
      if (!isStale()) setBusy(false);
    }
  }

  /** Selection from the graph or the details panel: a whole file, no symbol highlight. */
  function selectFile(id: number | null) {
    setSelectedId(id);
    setHighlightSymbolId(null);
  }

  /** Select a file in the graph, pan to it, and highlight one of its classes/functions (if given). */
  function focusNode(fileNodeId: number, symbolId: number | null) {
    setSelectedId(fileNodeId);
    setHighlightSymbolId(symbolId);
    setFocus({ nodeId: fileNodeId });
  }

  function selectSearchResult(result: SearchResult) {
    focusNode(result.file_node_id, result.kind === "file" ? null : result.id);
  }

  function selectSource(source: SourceReference) {
    focusNode(source.file_node_id, source.kind === "file" ? null : source.node_id);
  }

  const selectedFile = graph?.nodes.find((n) => n.id === selectedId) ?? null;

  return (
    <div className={styles.app}>
      <header className={styles.header}>
        <span className={styles.logo}>RepoGraph</span>
        <ImportForm onSubmit={analyze} busy={busy} repo={repo} error={error} />
      </header>

      <div className={styles.body}>
        <Sidebar
          repo={repo}
          graph={graph}
          onSearchSelect={selectSearchResult}
          onSourceSelect={selectSource}
        />

        <main className={styles.main}>
          {graph && repo ? (
            <GraphView
              key={repo.id}
              graph={graph}
              selectedId={selectedId}
              onSelect={selectFile}
              focus={focus}
            />
          ) : (
            <div className={styles.empty}>
              {busy ? "Analyzing repository…" : "Paste a public Python repository URL and click Analyze."}
            </div>
          )}
        </main>

        {graph && selectedFile && (
          <DetailsPanel
            graph={graph}
            file={selectedFile}
            highlightSymbolId={highlightSymbolId}
            onSelect={selectFile}
          />
        )}
      </div>
    </div>
  );
}
