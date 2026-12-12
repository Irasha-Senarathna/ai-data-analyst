import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import AskPanel from "../components/AskPanel";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn());
});

function typeQuestion(text: string) {
  const input = screen.getByLabelText(/ask a question/i);
  fireEvent.change(input, { target: { value: text } });
  return input;
}

test("submitting a question posts to /ask and renders the answer", async () => {
  const mockResponse = {
    answer: "Mock explanation: revenue is 154471.36.",
    metric: "revenue",
    dimensions: [],
    grain: null,
    sql: "select sum(order_value) as revenue from marts.fct_orders",
    columns: ["revenue"],
    rows: [{ revenue: 154471.36 }],
    chart: { type: "number", x: null, y: "revenue", data: [{ revenue: 154471.36 }] },
    provider: "mock",
    notes: [],
  };
  vi.mocked(fetch).mockResolvedValue({
    ok: true,
    json: async () => mockResponse,
  } as Response);

  render(<AskPanel />);
  typeQuestion("What was total revenue in 2017?");
  fireEvent.click(screen.getByRole("button", { name: /ask/i }));

  await waitFor(() => {
    expect(screen.getByTestId("answer").textContent).toContain("154471.36");
  });

  expect(fetch).toHaveBeenCalledWith(
    expect.stringContaining("/ask"),
    expect.objectContaining({
      method: "POST",
      body: JSON.stringify({ question: "What was total revenue in 2017?" }),
    }),
  );
  expect(screen.getByText("revenue")).toBeDefined();
});

test("a failed request shows the error message", async () => {
  vi.mocked(fetch).mockResolvedValue({
    ok: false,
    json: async () => ({ detail: "could not match a metric to this question." }),
  } as Response);

  render(<AskPanel />);
  typeQuestion("What is the meaning of life?");
  fireEvent.click(screen.getByRole("button", { name: /ask/i }));

  await waitFor(() => {
    expect(screen.getByRole("alert").textContent).toContain("could not match a metric");
  });
});

test("the ask button is disabled until a question is typed", () => {
  render(<AskPanel />);

  expect((screen.getByRole("button", { name: /ask/i }) as HTMLButtonElement).disabled).toBe(
    true,
  );

  typeQuestion("revenue?");

  expect((screen.getByRole("button", { name: /ask/i }) as HTMLButtonElement).disabled).toBe(
    false,
  );
});
