"use client";

import { type FormEvent, type KeyboardEvent, useEffect, useRef, useState } from "react";
import { type Inline, isSafeSourceUrl, parseAnswer } from "@/lib/answer";
import { type AskResponse, MAX_QUESTION_LENGTH, type SourceReference, askRepository } from "@/lib/api";
import styles from "./AskPanel.module.css";

const MIN_QUESTION_LENGTH = 3;

type AskState =
  | { status: "idle" }
  | { status: "loading"; question: string }
  | { status: "done"; response: AskResponse }
  | { status: "error"; question: string; message: string };

interface AskPanelProps {
  repositoryId: number;
  onSelectSource: (source: SourceReference) => void;
}

const KIND_LABEL: Record<SourceReference["kind"], string> = { file: "file", class: "class", function: "def" };

const sourceNumber = (id: string) => id.replace(/^S/, "");

/**
 * Ask a natural-language question; shows the answer with citations to the exact code it was based on.
 * Remount (via `key`) when the repository changes.
 */
export default function AskPanel({ repositoryId, onSelectSource }: AskPanelProps) {
  const [question, setQuestion] = useState("");
  const [state, setState] = useState<AskState>({ status: "idle" });
  const [activeSource, setActiveSource] = useState<string | null>(null);
  const controllerRef = useRef<AbortController | null>(null);

  useEffect(() => () => controllerRef.current?.abort(), []);

  const trimmed = question.trim();
  const loading = state.status === "loading";
  const canSubmit = !loading && trimmed.length >= MIN_QUESTION_LENGTH;

  async function submit() {
    if (!canSubmit) return;
    controllerRef.current?.abort();
    const controller = new AbortController();
    controllerRef.current = controller;
    setActiveSource(null);
    setState({ status: "loading", question: trimmed });
    try {
      const response = await askRepository(repositoryId, trimmed, controller.signal);
      if (!controller.signal.aborted) setState({ status: "done", response });
    } catch (err) {
      if (controller.signal.aborted) return;
      const message = err instanceof Error ? err.message : "Something went wrong.";
      setState({ status: "error", question: trimmed, message });
    }
  }

  function onSubmit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    void submit();
  }

  function onKeyDown(e: KeyboardEvent<HTMLTextAreaElement>) {
    // Enter asks; Shift+Enter inserts a newline.
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      void submit();
    }
  }

  function select(source: SourceReference) {
    setActiveSource(source.id);
    onSelectSource(source);
  }

  return (
    <section className={styles.panel} aria-label="Ask about this codebase">
      <h3 className={styles.heading}>Ask about this codebase</h3>
      <form className={styles.form} onSubmit={onSubmit}>
        <textarea
          className={styles.input}
          rows={3}
          placeholder="How does token signing work?"
          aria-label="Question about this codebase"
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          onKeyDown={onKeyDown}
          maxLength={MAX_QUESTION_LENGTH}
          disabled={loading}
        />
        <div className={styles.formFooter}>
          {question.length > MAX_QUESTION_LENGTH * 0.8 ? (
            <span className={styles.counter}>
              {question.length}/{MAX_QUESTION_LENGTH}
            </span>
          ) : (
            <span className={styles.counter}>Enter to ask</span>
          )}
          <button className={styles.button} type="submit" disabled={!canSubmit}>
            {loading ? "Asking…" : "Ask"}
          </button>
        </div>
      </form>

      {state.status === "idle" && (
        <p className={styles.hint}>
          Answers come only from this repository&apos;s Python code and cite the exact lines they use. Wrap names
          in `backticks` to match them exactly.
        </p>
      )}

      {state.status === "loading" && (
        <p className={styles.hint} role="status">
          Reading the relevant code and writing an answer… this can take up to a minute.
        </p>
      )}

      {state.status === "error" && (
        <div className={styles.error} role="alert">
          <p>{state.message}</p>
          <button type="button" className={styles.retry} onClick={() => void submit()} disabled={!canSubmit}>
            Try again
          </button>
        </div>
      )}

      {state.status === "done" && (
        <Answer response={state.response} activeSource={activeSource} onSelect={select} />
      )}
    </section>
  );
}

function Answer({
  response,
  activeSource,
  onSelect,
}: {
  response: AskResponse;
  activeSource: string | null;
  onSelect: (source: SourceReference) => void;
}) {
  const byId = new Map(response.sources.map((s) => [s.id, s]));
  const blocks = parseAnswer(response.answer, new Set(byId.keys()));
  const cited = response.sources.filter((s) => s.cited);
  const others = response.sources.filter((s) => !s.cited);

  function renderInline(parts: Inline[]) {
    return parts.map((part, i) => {
      if (part.type === "text") return <span key={i}>{part.text}</span>;
      if (part.type === "code") return <code key={i}>{part.text}</code>;
      return (
        <span key={i} className={styles.cites}>
          {part.ids.map((id) => {
            const source = byId.get(id)!;
            return (
              <button
                key={id}
                type="button"
                className={styles.cite}
                onClick={() => onSelect(source)}
                title={`${source.path}:${source.start_line}-${source.end_line}`}
                aria-label={`Source ${sourceNumber(id)}: ${source.path} lines ${source.start_line}-${source.end_line}`}
              >
                {sourceNumber(id)}
              </button>
            );
          })}
        </span>
      );
    });
  }

  return (
    <div className={styles.result} aria-label="Answer">
      <p className={styles.question}>{response.question}</p>
      {!response.answerable && (
        <p className={styles.notice} role="note">
          The retrieved code wasn&apos;t enough for a confident answer.
        </p>
      )}
      <div className={styles.answer}>
        {blocks.map((block, i) =>
          block.type === "paragraph" ? (
            <p key={i}>{renderInline(block.content)}</p>
          ) : (
            <ul key={i}>
              {block.items.map((item, j) => (
                <li key={j}>{renderInline(item)}</li>
              ))}
            </ul>
          ),
        )}
      </div>

      <h4 className={styles.subheading}>Sources</h4>
      {cited.length === 0 ? (
        <p className={styles.hint}>No sources were cited.</p>
      ) : (
        <SourceList sources={cited} activeSource={activeSource} onSelect={onSelect} />
      )}
      {others.length > 0 && (
        <details className={styles.more}>
          <summary>Also searched {others.length} other excerpt{others.length === 1 ? "" : "s"}</summary>
          <SourceList sources={others} activeSource={activeSource} onSelect={onSelect} />
        </details>
      )}
      <p className={styles.model}>Answered by {response.model}</p>
    </div>
  );
}

function SourceList({
  sources,
  activeSource,
  onSelect,
}: {
  sources: SourceReference[];
  activeSource: string | null;
  onSelect: (source: SourceReference) => void;
}) {
  return (
    <ol className={styles.sources}>
      {sources.map((s) => (
        <li key={s.id} className={`${styles.source} ${s.id === activeSource ? styles.active : ""}`}>
          <span className={styles.number}>{sourceNumber(s.id)}</span>
          <button
            type="button"
            className={styles.sourceMain}
            onClick={() => onSelect(s)}
            title="Show in graph"
          >
            <span className={styles.sourceName}>
              <span className={styles.kind}>{KIND_LABEL[s.kind]}</span> <code>{s.name}</code>
            </span>
            <span className={styles.location}>
              {s.path}:{s.start_line}-{s.end_line}
            </span>
          </button>
          {isSafeSourceUrl(s.url) && (
            <a
              className={styles.external}
              href={s.url}
              target="_blank"
              rel="noopener noreferrer"
              aria-label={`Open ${s.path} lines ${s.start_line}-${s.end_line} on GitHub`}
              title="Open on GitHub"
            >
              ↗
            </a>
          )}
        </li>
      ))}
    </ol>
  );
}
