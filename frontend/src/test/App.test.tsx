import { render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import App from "../App";
import { DiffViewer } from "../components/DiffViewer";

describe("DevSquad Mission Control UI", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it("renders repository onboarding and connects to live API endpoints", async () => {
    globalThis.fetch = vi.fn().mockImplementation(async (url: string) => {
      if (String(url).endsWith("/api/projects")) {
        return {
          ok: true,
          json: async () => [
            {
              id: "proj-1",
              name: "demo-ecommerce",
              repo_url_or_path: "/examples/demo-ecommerce",
              is_remote_github: false,
              github_repo_full_name: null,
              default_branch: "main",
              owner_id: "local-operator",
              created_at: new Date().toISOString(),
            },
          ],
        };
      }
      if (String(url).includes("/index")) {
        return {
          ok: true,
          json: async () => ({
            project_id: "proj-1",
            status: "ready",
            chunk_count: 24,
            file_count: 8,
          }),
        };
      }
      return { ok: true, json: async () => [] };
    }) as unknown as typeof fetch;

    render(<App />);
    expect(screen.getByText("DevSquad AI")).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.getByText("demo-ecommerce")).toBeInTheDocument();
      expect(screen.getByText("24 / 8")).toBeInTheDocument();
    });
  });

  it("renders syntax-highlighted diff and blocking reviewer findings", () => {
    render(
      <DiffViewer
        diff={"diff --git a/app.py b/app.py\n--- a/app.py\n+++ b/app.py\n@@ -1 +1,2 @@\n def ok(): pass\n+def coupon(): return 10"}
        diffSha256="abcdef0123456789abcdef0123456789"
        changedFiles={["app.py"]}
        findings={[
          {
            severity: "blocking",
            category: "security",
            path: "app.py",
            line: 2,
            message: "Validate negative coupon rate",
            suggested_fix: "Check rate >= 0",
          },
        ]}
      />
    );
    expect(screen.getByText("Validate negative coupon rate")).toBeInTheDocument();
    expect(screen.getByText("+def coupon(): return 10")).toBeInTheDocument();
  });
});
