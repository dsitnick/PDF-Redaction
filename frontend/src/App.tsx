import { useEffect, useState } from "react";
import { uploadDocument, type DocumentInfo, type UploadRequest } from "./api";
import ReviewView from "./components/ReviewView";
import UploadForm from "./components/UploadForm";
import "./App.css";

type BackendStatus = "checking" | "ok" | "unreachable";

export default function App() {
  const [backend, setBackend] = useState<BackendStatus>("checking");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [doc, setDoc] = useState<DocumentInfo | null>(null);
  const [progress, setProgress] = useState<number | null>(null);

  useEffect(() => {
    fetch("/api/health")
      .then((res) => (res.ok ? res.json() : Promise.reject(res.status)))
      .then((data: { status: string }) => setBackend(data.status === "ok" ? "ok" : "unreachable"))
      .catch(() => setBackend("unreachable"));
  }, []);

  const handleUpload = async (request: UploadRequest) => {
    setBusy(true);
    setError(null);
    setDoc(null);
    setProgress(0);
    try {
      setDoc(await uploadDocument(request, setProgress));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Upload failed.");
    } finally {
      setBusy(false);
      setProgress(null);
    }
  };

  if (doc) {
    return (
      <div className="app app-wide">
        <header className="app-header">
          <h1>Review redactions</h1>
          <div className="header-actions">
            <button onClick={() => setDoc(null)}>Upload another document</button>
            <span className={`backend backend-${backend}`}>Backend: {backend}</span>
          </div>
        </header>
        <ReviewView documentId={doc.id} />
      </div>
    );
  }

  return (
    <div className="app">
      <header className="app-header">
        <h1>PDF Redaction</h1>
        <span className={`backend backend-${backend}`}>Backend: {backend}</span>
      </header>

      <main>
        <UploadForm busy={busy} progress={progress} onSubmit={handleUpload} />

        {error && (
          <div className="error" role="alert">
            {error}
          </div>
        )}
      </main>
    </div>
  );
}
