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
