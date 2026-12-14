// Client for the backend API. The upload endpoint does not exist yet; this
// file defines the contract the backend is expected to implement.

export const CATEGORIES = [
  { id: "names", label: "Names" },
  { id: "addresses", label: "Addresses" },
  { id: "ssn", label: "Social Security numbers" },
  { id: "emails", label: "Email addresses" },
  { id: "phones", label: "Phone numbers" },
] as const;

export type Category = (typeof CATEGORIES)[number]["id"];

export interface UploadRequest {
  file: File;
  instructions: string;
  categories: Category[];
}

export interface DocumentInfo {
  id: string;
  filename: string;
  page_count: number;
}

export class ApiError extends Error {}

function errorMessage(status: number, body: string): string {
  if (status === 404 || status === 405) return "The server does not support uploads yet.";
  try {
    const parsed = JSON.parse(body);
    if (typeof parsed?.detail === "string") return parsed.detail;
  } catch {
    // No JSON body; fall through to a generic message.
  }
  return `Upload failed with status ${status}.`;
}

/**
 * Uploads the PDF with its redaction guidance as multipart form data:
 * `file`, `instructions`, and one `categories` field per selected category.
 * Uses XMLHttpRequest because fetch cannot report upload progress.
 */
export function uploadDocument(
  { file, instructions, categories }: UploadRequest,
  onProgress: (fraction: number) => void,
): Promise<DocumentInfo> {
  const form = new FormData();
  form.append("file", file);
  form.append("instructions", instructions);
  categories.forEach((c) => form.append("categories", c));

  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", "/api/documents");
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) onProgress(e.loaded / e.total);
    };
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) {
        try {
          resolve(JSON.parse(xhr.responseText) as DocumentInfo);
        } catch {
          reject(new ApiError("The server sent an unreadable response."));
        }
      } else {
        reject(new ApiError(errorMessage(xhr.status, xhr.responseText)));
      }
    };
    xhr.onerror = () => reject(new ApiError("Could not reach the server. Is the backend running?"));
    xhr.send(form);
  });
}

// ---------------------------------------------------------------------------
// Review (FR-04)
// ---------------------------------------------------------------------------

/** [x0, y0, x1, y1] in PDF points, origin at the top left of the page. */
export type Rect = [number, number, number, number];

export interface PageSize {
  width: number;
  height: number;
}

export interface DocumentDetail extends DocumentInfo {
  pages: PageSize[];
}

export interface Redaction {
  id: string;
  page: number; // 1-based
  rects: Rect[]; // one per line of text, or one drawn box
  text: string; // filled in by the server when empty
  category: string;
  reason: string;
  source: "scan" | "user";
  status: "proposed" | "approved";
}

export interface ScanStatus {
  status: "scanning" | "done" | "failed";
  error?: string;
  progress?: { step: string; done: number; total: number }; // while scanning
}

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(url, init);
  } catch {
    throw new ApiError("Could not reach the server. Is the backend running?");
  }
  const body = await res.text();
  if (!res.ok) {
    let message = `Request failed with status ${res.status}.`;
    try {
      const parsed = JSON.parse(body);
      if (typeof parsed?.detail === "string") message = parsed.detail;
    } catch {
      // Keep the generic message.
    }
    throw new ApiError(message);
  }
  return JSON.parse(body) as T;
}

export const getDocument = (id: string) => request<DocumentDetail>(`/api/documents/${id}`);

export const getScanStatus = (id: string) => request<ScanStatus>(`/api/documents/${id}/scan`);

export const getRedactions = (id: string) => request<Redaction[]>(`/api/documents/${id}/redactions`);

/** Replaces the document's whole redaction list and returns it as the server stored it. */
export const saveRedactions = (id: string, redactions: Redaction[]) =>
  request<Redaction[]>(`/api/documents/${id}/redactions`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(redactions),
  });

export const pageImageUrl = (id: string, page: number) => `/api/documents/${id}/pages/${page}/image`;

// ---------------------------------------------------------------------------
// Permanent redaction and verification (FR-05, FR-06)
// ---------------------------------------------------------------------------

export interface VerificationIssue {
  id?: string; // the redaction this is about, when it is tied to a box
  page: number; // 0 when not tied to a page (metadata, elsewhere in the document)
  text: string;
  problem: string;
}

export interface ApplyStatus {
  status: "none" | "applying" | "done" | "failed";
  progress?: { step: string; done: number; total: number };
  error?: string;
  verification?: {
    passed: boolean;
    checked: number;
    failures: VerificationIssue[];
    warnings: VerificationIssue[];
  };
}

export const startApply = (id: string) => request<ApplyStatus>(`/api/documents/${id}/apply`, { method: "POST" });

export const getApplyStatus = (id: string) => request<ApplyStatus>(`/api/documents/${id}/apply`);

/** Copy with /Redact annotations for every current box; nothing removed. */
export const annotatedPdfUrl = (id: string) => `/api/documents/${id}/annotated.pdf`;

/** Final PDF; the server only serves it after verification passed. */
export const redactedPdfUrl = (id: string) => `/api/documents/${id}/redacted.pdf`;
