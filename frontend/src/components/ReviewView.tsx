import { useEffect, useRef, useState } from "react";
import {
  getDocument,
  getRedactions,
  getScanStatus,
  pageImageUrl,
  saveRedactions,
  type DocumentDetail,
  type Rect,
  type Redaction,
  type ScanStatus,
} from "../api";
import FinishPanel from "./FinishPanel";
import PageView, { type Selection } from "./PageView";

interface Props {
  documentId: string;
}

type SaveState = { kind: "idle" } | { kind: "saving" } | { kind: "saved" } | { kind: "error"; message: string };

const errorText = (err: unknown) => (err instanceof Error ? err.message : "Something went wrong.");

/** Review screen (FR-04): see proposed redactions on the pages, add, change, remove and approve them. */
export default function ReviewView({ documentId }: Props) {
  const [doc, setDoc] = useState<DocumentDetail | null>(null);
  const [scan, setScan] = useState<ScanStatus | null>(null);
  const [redactions, setRedactionsState] = useState<Redaction[] | null>(null);
  // Mirror of `redactions` so updates and saves always start from the latest list.
  const current = useRef<Redaction[] | null>(null);
  const setRedactions = (list: Redaction[]) => {
    current.current = list;
    setRedactionsState(list);
  };
  const [selected, setSelected] = useState<Selection | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [save, setSave] = useState<SaveState>({ kind: "idle" });
  const [revision, setRevision] = useState(0); // counts edits, so the finish panel knows its result is stale
  const [applying, setApplying] = useState(false); // edits are locked while the server redacts

  // Load the document, wait for the scan to finish, then load its redactions.
  useEffect(() => {
    let cancelled = false;
    let timer: number | undefined;
    const poll = async () => {
      try {
        const status = await getScanStatus(documentId);
        if (cancelled) return;
        setScan(status);
        if (status.status === "scanning") {
          timer = window.setTimeout(poll, 1500);
        } else {
          const list = await getRedactions(documentId);
          if (!cancelled) setRedactions(list);
        }
      } catch (err) {
        if (!cancelled) setLoadError(errorText(err));
      }
    };
    getDocument(documentId)
      .then((d) => {
        if (cancelled) return;
        setDoc(d);
        poll();
      })
      .catch((err) => !cancelled && setLoadError(errorText(err)));
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [documentId]);

  // Saving: every change sends the whole list. Only one request runs at a time;
  // changes made meanwhile are sent as soon as it finishes.
  const version = useRef(0);
  const saving = useRef(false);
  const pending = useRef<Redaction[] | null>(null);

  const flush = async () => {
    if (saving.current || !pending.current) return;
    saving.current = true;
    const list = pending.current;
    pending.current = null;
    const sentVersion = version.current;
    setSave({ kind: "saving" });
    try {
      const stored = await saveRedactions(documentId, list);
      // The server fills in the text under new or changed boxes. Use its copy
      // unless the user changed something while the request was running.
      if (version.current === sentVersion) setRedactions(stored);
      setSave({ kind: "saved" });
    } catch (err) {
      setSave({ kind: "error", message: errorText(err) });
    } finally {
      saving.current = false;
      if (pending.current) flush();
    }
  };

  const update = (change: (list: Redaction[]) => Redaction[]) => {
    if (!current.current || applying) return;
    setRevision((r) => r + 1);
    const next = change(current.current);
    setRedactions(next);
    version.current += 1;
    pending.current = next;
    flush();
  };

  const addBox = (page: number, rect: Rect) => {
    const id = crypto.randomUUID();
    update((list) => [
      ...list,
      { id, page, rects: [rect], text: "", category: "", reason: "", source: "user", status: "proposed" },
    ]);
    setSelected({ id, rectIndex: 0 });
  };

  const changeRect = (id: string, rectIndex: number, rect: Rect) =>
    update((list) =>
      list.map((r) =>
        // Clearing the text makes the server read the text under the new position.
        r.id === id ? { ...r, rects: r.rects.map((old, i) => (i === rectIndex ? rect : old)), text: "" } : r,
      ),
    );

  const remove = (id: string) => {
    update((list) => list.filter((r) => r.id !== id));
    setSelected((s) => (s?.id === id ? null : s));
  };

  const setStatus = (ids: string[] | "all", status: Redaction["status"]) =>
    update((list) => list.map((r) => (ids === "all" || ids.includes(r.id) ? { ...r, status } : r)));

  // Delete or Backspace removes the selected redaction, unless the user is typing.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement;
      if (target.closest("input, textarea, select")) return;
      if ((e.key === "Delete" || e.key === "Backspace") && selected) {
        e.preventDefault();
        remove(selected.id);
      } else if (e.key === "Escape") {
        setSelected(null);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  const focus = (r: Redaction) => {
    setSelected({ id: r.id, rectIndex: 0 });
    document.querySelector(`[data-page="${r.page}"]`)?.scrollIntoView({ behavior: "smooth", block: "center" });
  };

  if (loadError) {
    return (
      <div className="error" role="alert">
        {loadError}
      </div>
    );
  }
  if (!doc || !scan) return <div className="panel">Loading document…</div>;

  const approved = redactions?.filter((r) => r.status === "approved").length ?? 0;
  const sorted = [...(redactions ?? [])].sort((a, b) => a.page - b.page || a.rects[0][1] - b.rects[0][1] || a.rects[0][0] - b.rects[0][0]);

  return (
    <div className="review">
      <div className="pages">
        {doc.pages.map((size, i) => (
          <PageView
            key={i}
            page={i + 1}
            size={size}
            imageUrl={pageImageUrl(documentId, i + 1)}
            redactions={redactions?.filter((r) => r.page === i + 1) ?? []}
            selected={selected}
            onSelect={setSelected}
            onCreate={(rect) => redactions && addBox(i + 1, rect)}
            onChangeRect={changeRect}
          />
        ))}
      </div>

      <aside className="panel sidebar">
        <h2>{doc.filename}</h2>
        {scan.status === "scanning" && (
          <div className="scan-progress">
            <p className="muted">
              Scanning for sensitive content…
              {scan.progress && (
                <>
                  <br />
                  {scan.progress.step}: page {Math.min(scan.progress.done + 1, scan.progress.total)} of {scan.progress.total}
                </>
              )}
            </p>
            {scan.progress && scan.progress.total > 0 && <progress max={scan.progress.total} value={scan.progress.done} />}
          </div>
        )}
        {scan.status === "failed" && (
          <p className="field-error">The automatic scan failed: {scan.error?.replace(/\.$/, "")}. You can still add redactions by hand.</p>
        )}

        {redactions && (
          <>
            <p className="muted">
              {redactions.length} {redactions.length === 1 ? "redaction" : "redactions"}, {approved} approved.
              Drag on a page to add a box.
            </p>
            <div className="bulk">
              <button className="primary" disabled={approved === redactions.length} onClick={() => setStatus("all", "approved")}>
                Approve all
              </button>
              <button disabled={approved === 0} onClick={() => setStatus("all", "proposed")}>
                Unapprove all
              </button>
            </div>

            <ul className="redaction-list">
              {sorted.map((r) => (
                <li
                  key={r.id}
                  className={`redaction-item${selected?.id === r.id ? " selected" : ""}`}
                  onClick={() => focus(r)}
                >
                  <div className="redaction-text">{r.text || <em className="muted">No text under this box</em>}</div>
                  <div className="redaction-meta">
                    Page {r.page}
                    {r.category && ` · ${r.category}`} · {r.source === "scan" ? "found by scan" : "added by you"}
                  </div>
                  {r.reason && <div className="redaction-meta">{r.reason}</div>}
                  <div className="redaction-actions" onClick={(e) => e.stopPropagation()}>
                    {r.status === "approved" ? (
                      <button onClick={() => setStatus([r.id], "proposed")}>✓ Approved</button>
                    ) : (
                      <button onClick={() => setStatus([r.id], "approved")}>Approve</button>
                    )}
                    <button onClick={() => remove(r.id)}>Remove</button>
                  </div>
                </li>
              ))}
            </ul>

            <FinishPanel
              documentId={documentId}
              redactions={redactions}
              revision={revision}
              canApply={scan.status !== "scanning" && save.kind !== "saving" && save.kind !== "error"}
              onApplyingChange={setApplying}
              onShowRedaction={(id) => {
                const r = redactions.find((x) => x.id === id);
                if (r) focus(r);
              }}
            />

            <p className={`save-state${save.kind === "error" ? " field-error" : " muted"}`}>
              {save.kind === "saving" && "Saving…"}
              {save.kind === "saved" && "All changes saved."}
              {save.kind === "error" && `Could not save: ${save.message}`}
            </p>
          </>
        )}
      </aside>
    </div>
  );
}
