import { useState, type FormEvent } from "react";
import { CATEGORIES, type Category, type UploadRequest } from "../api";

interface Props {
  busy: boolean;
  progress: number | null; // 0..1 while uploading
  onSubmit: (request: UploadRequest) => void;
}

const isPdf = (f: File) => f.type === "application/pdf" || f.name.toLowerCase().endsWith(".pdf");

export default function UploadForm({ busy, progress, onSubmit }: Props) {
  const [file, setFile] = useState<File | null>(null);
  const [fileError, setFileError] = useState<string | null>(null);
  const [instructions, setInstructions] = useState("");
  const [categories, setCategories] = useState<Category[]>(CATEGORIES.map((c) => c.id));

  const pickFile = (f: File | null) => {
    if (f && !isPdf(f)) {
      setFile(null);
      setFileError("Please choose a PDF file.");
      return;
    }
    setFileError(null);
    setFile(f);
  };

  const toggleCategory = (id: Category) =>
    setCategories((prev) => (prev.includes(id) ? prev.filter((c) => c !== id) : [...prev, id]));

  const hasGuidance = instructions.trim() !== "" || categories.length > 0;
  const canSubmit = !busy && file !== null && hasGuidance;

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (file && hasGuidance) onSubmit({ file, instructions: instructions.trim(), categories });
  };

  return (
    <form className="panel" onSubmit={submit}>
      <h2>Upload a document</h2>

      <label className="field">
        <span>PDF document</span>
        <input type="file" accept="application/pdf,.pdf" onChange={(e) => pickFile(e.target.files?.[0] ?? null)} />
      </label>
      {fileError && <p className="field-error">{fileError}</p>}

      <fieldset className="field categories">
        <legend>Redact</legend>
        {CATEGORIES.map((c) => (
          <label key={c.id} className="checkbox">
            <input type="checkbox" checked={categories.includes(c.id)} onChange={() => toggleCategory(c.id)} />
            {c.label}
          </label>
        ))}
      </fieldset>

      <label className="field">
        <span>Additional instructions</span>
        <textarea
          rows={4}
          value={instructions}
          placeholder="e.g. Redact witness names but retain plaintiff names."
          onChange={(e) => setInstructions(e.target.value)}
        />
      </label>
      {!hasGuidance && <p className="field-error">Select at least one category or write instructions.</p>}

      {busy && progress !== null && (
        <div className="upload-progress">
          <progress max={1} value={progress} />
          <span>{progress < 1 ? `Uploading… ${Math.round(progress * 100)}%` : "Upload complete, waiting for server…"}</span>
        </div>
      )}

      <button type="submit" className="primary" disabled={!canSubmit}>
        {busy ? "Uploading…" : "Upload"}
      </button>
    </form>
  );
}
