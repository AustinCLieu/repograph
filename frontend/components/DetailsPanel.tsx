"use client";

import { useEffect, useRef } from "react";
import type { Graph, GraphNode } from "@/lib/api";
import styles from "./DetailsPanel.module.css";

interface DetailsPanelProps {
  graph: Graph;
  file: GraphNode;
  /** Class/function to highlight (e.g. chosen from search). */
  highlightSymbolId?: number | null;
  onSelect: (id: number | null) => void;
}

export default function DetailsPanel({ graph, file, highlightSymbolId = null, onSelect }: DetailsPanelProps) {
  const highlightRef = useRef<HTMLLIElement>(null);
  useEffect(() => {
    highlightRef.current?.scrollIntoView({ block: "nearest" });
  }, [highlightSymbolId, file.id]);

  const byId = new Map(graph.nodes.map((n) => [n.id, n]));
  const imports = graph.edges.filter((e) => e.source === file.id).map((e) => byId.get(e.target));
  const importedBy = graph.edges.filter((e) => e.target === file.id).map((e) => byId.get(e.source));
  const symbols = [...file.symbols].sort((a, b) => a.start_line - b.start_line);

  return (
    <aside className={styles.panel} aria-label="File details">
      <div className={styles.header}>
        <div className={styles.titles}>
          <h2 className={styles.title}>{file.name}</h2>
          <code className={styles.path}>{file.path}</code>
        </div>
        <button className={styles.close} onClick={() => onSelect(null)} aria-label="Close details">
          ×
        </button>
      </div>

      <section className={styles.section}>
        <h3 className={styles.heading}>Classes &amp; functions ({symbols.length})</h3>
        {symbols.length === 0 ? (
          <p className={styles.empty}>No top-level classes or functions.</p>
        ) : (
          <ul className={styles.list}>
            {symbols.map((s) => (
              <li
                key={s.id}
                ref={s.id === highlightSymbolId ? highlightRef : undefined}
                className={`${styles.symbol} ${s.id === highlightSymbolId ? styles.highlight : ""}`}
                aria-current={s.id === highlightSymbolId ? "true" : undefined}
              >
                <span className={`${styles.badge} ${s.kind === "class" ? styles.cls : styles.fn}`}>
                  {s.kind === "class" ? "class" : "def"}
                </span>
                <code className={styles.symbolName}>{s.name}</code>
                <span className={styles.lines}>
                  L{s.start_line}–{s.end_line}
                </span>
              </li>
            ))}
          </ul>
        )}
      </section>

      <FileList title="Imports" files={imports} onSelect={onSelect} />
      <FileList title="Imported by" files={importedBy} onSelect={onSelect} />
    </aside>
  );
}

function FileList({
  title,
  files,
  onSelect,
}: {
  title: string;
  files: (GraphNode | undefined)[];
  onSelect: (id: number) => void;
}) {
  const present = files.filter((f): f is GraphNode => f !== undefined);
  return (
    <section className={styles.section}>
      <h3 className={styles.heading}>
        {title} ({present.length})
      </h3>
      {present.length === 0 ? (
        <p className={styles.empty}>None</p>
      ) : (
        <ul className={styles.list}>
          {present.map((f) => (
            <li key={f.id}>
              <button className={styles.link} onClick={() => onSelect(f.id)} title={f.path}>
                {f.path}
              </button>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
