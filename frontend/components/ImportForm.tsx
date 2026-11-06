"use client";

import { type FormEvent, useState } from "react";
import type { Repository } from "@/lib/api";
import styles from "./ImportForm.module.css";

interface ImportFormProps {
  onSubmit: (url: string) => void;
  busy: boolean;
  repo: Repository | null;
  error: string | null;
}

export default function ImportForm({ onSubmit, busy, repo, error }: ImportFormProps) {
  const [url, setUrl] = useState("https://github.com/pallets/itsdangerous");

  function handleSubmit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const trimmed = url.trim();
    if (trimmed && !busy) onSubmit(trimmed);
  }

  const showProgress = busy && repo !== null && (repo.status === "pending" || repo.status === "parsing");

  return (
    <div className={styles.wrapper}>
      <form className={styles.form} onSubmit={handleSubmit}>
        <input
          className={styles.input}
          type="text"
          inputMode="url"
          placeholder="https://github.com/owner/repo"
          value={url}
          onChange={(e) => setUrl(e.target.value)}
          aria-label="GitHub repository URL"
          disabled={busy}
        />
        <button className={styles.button} type="submit" disabled={busy || url.trim() === ""}>
          {busy ? "Analyzing…" : "Analyze"}
        </button>
      </form>

      {showProgress && <Progress repo={repo} />}

      {error && (
        <p className={styles.error} role="alert">
          {error}
        </p>
      )}
    </div>
  );
}

function Progress({ repo }: { repo: Repository }) {
  const { status, files_parsed, files_total } = repo;
  const known = status === "parsing" && files_total > 0;
  const percent = known ? Math.round((files_parsed / files_total) * 100) : 0;
  const label = known ? `Parsing ${files_parsed} / ${files_total} files` : status === "pending" ? "Queued…" : "Parsing…";

  return (
    <div className={styles.progress}>
      <div
        className={styles.track}
        role="progressbar"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={known ? percent : undefined}
        aria-label={label}
      >
        <div className={`${styles.bar} ${known ? "" : styles.indeterminate}`} style={known ? { width: `${percent}%` } : undefined} />
      </div>
      <span className={styles.label}>{label}</span>
    </div>
  );
}
