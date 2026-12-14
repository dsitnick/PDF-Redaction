import { useEffect, useRef, useState } from "react";
import {
  annotatedPdfUrl,
  getApplyStatus,
  redactedPdfUrl,
  startApply,
  type ApplyStatus,
  type Redaction,
  type VerificationIssue,
} from "../api";

interface Props {
  documentId: string;
  redactions: Redaction[];
  revision: number; // changes whenever the redactions are edited
  canApply: boolean; // false while scanning or saving
  onApplyingChange: (applying: boolean) => void;
  onShowRedaction: (id: string) => void; // jump to a box on the page
}

const errorText = (err: unknown) => (err instanceof Error ? err.message : "Something went wrong.");

/** Apply approved redactions, show verification and offer the downloads (FR-03, FR-05, FR-06, FR-07). */
export default function FinishPanel({ documentId, redactions, revision, canApply, onApplyingChange, onShowRedaction }: Props) {
  const [status, setStatus] = useState<ApplyStatus | null>(null);
  const [confirming, setConfirming] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Load the last result on open.
  useEffect(() => {
    getApplyStatus(documentId)
      .then(setStatus)
      .catch((err) => setError(errorText(err)));
  }, [documentId]);

  // An edit makes any earlier result stale (the server deletes it too).
  const firstRevision = useRef(revision);
  useEffect(() => {
    if (revision !== firstRevision.current) {
      setStatus({ status: "none" });
      setConfirming(false);
    }
  }, [revision]);

  const applying = status?.status === "applying";
  useEffect(() => onApplyingChange(applying), [applying, onApplyingChange]);

  // Poll while the server is working.
  useEffect(() => {
    if (!applying) return;
    const timer = window.setTimeout(() => {
      getApplyStatus(documentId)
        .then(setStatus)
        .catch((err) => setError(errorText(err)));
    }, 800);
    return () => window.clearTimeout(timer);
  }, [applying, status, documentId]);

  const approved = redactions.filter((r) => r.status === "approved").length;
  const unapproved = redactions.length - approved;

  const run = async () => {
    setConfirming(false);
    setError(null);
    try {
      setStatus(await startApply(documentId));
    } catch (err) {
      setError(errorText(err));
    }
  };

  const onRedactClick = () => (unapproved > 0 ? setConfirming(true) : run());
  const v = status?.status === "done" ? status.verification : undefined;

  return (
    <section className="finish">
      <h3>Finish</h3>

      <p className="muted small">
        <a href={annotatedPdfUrl(documentId)} download>
          Download annotated PDF
        </a>{" "}
        shows every box as a standard redaction mark. Nothing is removed from it yet.
      </p>

      {!applying && !v?.passed && !confirming && (
        <button className="primary" disabled={!canApply || approved === 0} onClick={onRedactClick}>
          Redact {approved} approved {approved === 1 ? "item" : "items"}
        </button>
      )}
      {approved === 0 && !applying && <p className="muted small">Approve at least one box to redact.</p>}

      {confirming && (
        <div className="confirm">
          <p>
            {unapproved} {unapproved === 1 ? "box is" : "boxes are"} not approved and will stay readable in the redacted
            PDF. Redact only the {approved} approved {approved === 1 ? "item" : "items"}?
          </p>
          <div className="bulk">
            <button className="primary" onClick={run}>
              Redact approved only
            </button>
            <button onClick={() => setConfirming(false)}>Cancel</button>
          </div>
        </div>
      )}

      {applying && (
        <div className="scan-progress">
          <p className="muted">
            {status?.progress?.step ?? "Working"}
            {status?.progress && status.progress.total > 1 && `: ${Math.min(status.progress.done + 1, status.progress.total)} of ${status.progress.total}`}…
          </p>
          {status?.progress && <progress max={Math.max(status.progress.total, 1)} value={status.progress.done} />}
        </div>
      )}

      {status?.status === "failed" && <p className="field-error">{status.error}</p>}
      {error && <p className="field-error">{error}</p>}

      {v?.passed && (
        <div className="result result-ok">
          <p>
            <strong>Verified.</strong> All {v.checked} approved {v.checked === 1 ? "box was" : "boxes were"} checked and
            no redacted text can be extracted from them.
          </p>
          <a className="button primary" href={redactedPdfUrl(documentId)} download>
            Download redacted PDF
          </a>
        </div>
      )}

      {v && !v.passed && (
        <div className="result result-fail">
          <p>
            <strong>Verification failed.</strong> The redacted PDF was not released because approved content may still be
            readable:
          </p>
          <IssueList issues={v.failures} onShow={onShowRedaction} />
          <p className="muted small">
            Click an item to jump to its box. Usually the box doesn't fully cover the text: drag its corners to enlarge
            it, then redact again.
          </p>
          <button onClick={onRedactClick} disabled={!canApply}>
            Redact again
          </button>
        </div>
      )}

      {v && v.warnings.length > 0 && (
        <details className="warnings">
          <summary>
            {v.warnings.length} approved {v.warnings.length === 1 ? "text appears" : "texts appear"} elsewhere, unredacted
          </summary>
          <p className="muted small">
            This can be intended (the same name kept in another role). Add boxes for any that should go, then redact
            again.
          </p>
          <IssueList issues={v.warnings} />
        </details>
      )}
    </section>
  );
}

function IssueList({ issues, onShow }: { issues: VerificationIssue[]; onShow?: (id: string) => void }) {
  return (
    <ul className="issues">
      {issues.map((i, n) => (
        <li
          key={n}
          className={i.id && onShow ? "clickable" : undefined}
          onClick={i.id && onShow ? () => onShow(i.id!) : undefined}
        >
          {i.text && <strong>{i.text}</strong>} {i.page > 0 && <span className="muted">(page {i.page})</span>}
          <div className="muted small">{i.problem}</div>
        </li>
      ))}
    </ul>
  );
}
