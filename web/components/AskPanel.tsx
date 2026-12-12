"use client";

import { useState } from "react";

type AskResponse = {
  answer: string;
  metric: string;
  dimensions: string[];
  grain: string | null;
  sql: string;
  columns: string[];
  rows: Record<string, unknown>[];
  chart: { type: string; x: string | null; y: string; data: Record<string, unknown>[] };
  provider: string;
  notes: string[];
};

// The M8 milestone wires this through Next's server so the browser never needs the API's
// address directly; for now (M5/M6) the browser calls the API straight, so its URL must be
// public. Defaults to the Docker Compose service name exposed on localhost.
const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

export default function AskPanel() {
  const [question, setQuestion] = useState("");
  const [result, setResult] = useState<AskResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  async function handleSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setLoading(true);
    setError(null);
    setResult(null);
    try {
      const response = await fetch(`${API_URL}/ask`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question }),
      });
      const body = await response.json();
      if (!response.ok) {
        throw new Error(body.detail ?? "The agent could not answer that question.");
      }
      setResult(body as AskResponse);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Something went wrong.");
    } finally {
      setLoading(false);
    }
  }

  return (
    <section aria-labelledby="ask-heading" className="flex flex-col gap-4">
      <h2 id="ask-heading" className="text-xl font-semibold">
        Try it
      </h2>
      <form onSubmit={handleSubmit} className="flex flex-col gap-2 sm:flex-row">
        <label htmlFor="question" className="sr-only">
          Ask a question about the data
        </label>
        <input
          id="question"
          name="question"
          value={question}
          onChange={(event) => setQuestion(event.target.value)}
          placeholder="What was total revenue in 2017?"
          className="flex-1 rounded-md border border-zinc-300 px-4 py-2 dark:border-zinc-700 dark:bg-zinc-900"
        />
        <button
          type="submit"
          disabled={loading || question.trim().length === 0}
          className="rounded-md bg-zinc-900 px-4 py-2 font-medium text-white disabled:opacity-50 dark:bg-zinc-100 dark:text-zinc-900"
        >
          {loading ? "Asking..." : "Ask"}
        </button>
      </form>

      {error && (
        <p
          role="alert"
          className="rounded-md bg-red-50 px-4 py-3 text-red-800 dark:bg-red-950 dark:text-red-200"
        >
          {error}
        </p>
      )}

      {result && (
        <div className="flex flex-col gap-3 rounded-lg border border-zinc-200 p-4 dark:border-zinc-800">
          <p data-testid="answer">{result.answer}</p>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead>
                <tr>
                  {result.columns.map((column) => (
                    <th
                      key={column}
                      className="border-b border-zinc-200 pb-1 pr-4 dark:border-zinc-800"
                    >
                      {column}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {result.rows.map((row, index) => (
                  <tr key={index}>
                    {result.columns.map((column) => (
                      <td key={column} className="pr-4 pt-1">
                        {String(row[column])}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <details>
            <summary className="cursor-pointer text-sm text-zinc-500">SQL used</summary>
            <pre className="mt-2 overflow-x-auto rounded bg-zinc-100 p-3 text-xs dark:bg-zinc-900">
              {result.sql}
            </pre>
          </details>
        </div>
      )}
    </section>
  );
}
