import { useEffect, useState } from "react";

type BackendStatus = "checking" | "ok" | "unreachable";

export default function App() {
  const [status, setStatus] = useState<BackendStatus>("checking");

  useEffect(() => {
    fetch("/api/health")
      .then((res) => (res.ok ? res.json() : Promise.reject(res.status)))
      .then((data: { status: string }) =>
        setStatus(data.status === "ok" ? "ok" : "unreachable"),
      )
      .catch(() => setStatus("unreachable"));
  }, []);

  return (
    <main>
      <h1>Test</h1>
      <p>Backend status: {status}</p>
    </main>
  );
}
