import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

const providers = { gmail: true, outlook: false };
vi.mock("../src/services/api", () => ({
  api: {
    get: vi.fn(async (path: string) =>
      path === "/mail/status"
        ? { encryption: true, providers, push: { gmail: false, outlook: false }, initial_sync_days: 45, retention_days: 180 }
        : { can_connect: true, connections: [] }),
    post: vi.fn(), del: vi.fn(),
  },
}));

import { MailboxPanel } from "../src/features/MailboxPanel";

function show() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={qc}><MailboxPanel candidateId={1} /></QueryClientProvider>);
}

describe("mailbox connect buttons", () => {
  afterEach(() => { cleanup(); providers.gmail = true; providers.outlook = false; });

  it("offers only the providers configured on the server (Gmail-only)", async () => {
    show();
    expect(await screen.findByRole("button", { name: "Connect Gmail" }, { timeout: 5000 })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Connect Outlook" })).toBeNull();
  });

  it("says so when no provider is configured", async () => {
    providers.gmail = false;
    show();
    expect(await screen.findByText("Mailbox connection is not set up on this server yet.", undefined, { timeout: 5000 })).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Connect/ })).toBeNull();
  });
});
