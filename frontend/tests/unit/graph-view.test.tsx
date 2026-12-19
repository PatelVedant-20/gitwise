import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { GraphView } from "@/components/graph/graph-view";
import { RepoProvider } from "@/components/repos/repo-context";
import { ApiError } from "@/lib/api/error";
import { api } from "@/lib/api/endpoints";
import type { Graph, GraphNode } from "@/lib/api/types";
import { axeViolations } from "../helpers/axe";
import { makeRepo, renderWithClient } from "../helpers/render";

let search = "";
const replace = vi.fn();
vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace }),
  useSearchParams: () => new URLSearchParams(search),
  usePathname: () => "/repos/3/graph",
}));
vi.mock("@/lib/api/endpoints", async (original) => {
  const real = await original<typeof import("@/lib/api/endpoints")>();
  return {
    ...real,
    api: { ...real.api, getGraph: vi.fn(), getArchitecture: vi.fn() },
  };
});
const getGraph = vi.mocked(api.getGraph);
const getArchitecture = vi.mocked(api.getArchitecture);

const folder = (label: string, over: Partial<GraphNode> = {}): GraphNode => ({
  id: `folder:${label}`,
  kind: "folder",
  label,
  path: label,
  files: 5,
  loc: 100,
  max_ccn: null,
  language: "python",
  internal_edges: 0,
  ...over,
});
const GRAPH: Graph = {
  depth: 1,
  expanded: [],
  truncated: false,
  nodes: [
    folder("app"),
    folder("web", { language: "typescript", files: 4 }),
    folder("tests", { files: 1 }),
    {
      ...folder("fastapi"),
      id: "external:fastapi",
      kind: "external",
      path: null,
      language: null,
    },
  ],
  edges: [
    { source: "folder:web", target: "folder:app", weight: 3, mutual: false },
    { source: "folder:tests", target: "folder:app", weight: 1, mutual: false },
    {
      source: "folder:app",
      target: "external:fastapi",
      weight: 2,
      mutual: false,
    },
  ],
};

function view() {
  return renderWithClient(
    <RepoProvider
      value={{ repo: makeRepo({ id: 3 }), mode: "static" as never }}
    >
      <GraphView />
    </RepoProvider>,
  );
}

beforeEach(() => {
  search = "";
  replace.mockReset();
  getGraph.mockReset().mockResolvedValue(GRAPH);
  getArchitecture.mockReset();
});

describe("GraphView, dependencies", () => {
  it("draws a button for every box with a spoken description, and has no axe violations", async () => {
    const { container } = view();
    const app = await screen.findByRole("button", {
      name: "app/ Python, 5 files",
    });
    // The name is the visible text (WCAG 2.5.3); the connections come as the description.
    expect(app).toHaveAccessibleDescription(
      "imported by tests/ and web/, uses fastapi",
    );
    expect(app).toHaveAttribute("aria-pressed", "false");
    expect(
      screen.getAllByRole("button", {
        name: /Python|TypeScript|external package/,
      }),
    ).toHaveLength(4);
    expect(getGraph).toHaveBeenCalledWith(3, {
      depth: 1,
      expand: [],
      external: false,
    });
    expect(await axeViolations(container)).toEqual([]);
  });

  it("selecting a box shows what it imports, and can be done from the keyboard", async () => {
    view();
    const app = await screen.findByRole("button", { name: /^app\// });
    app.focus();
    await userEvent.keyboard("{Enter}");
    expect(app).toHaveAttribute("aria-pressed", "true");
    const status = screen
      .getAllByRole("status")
      .find((s) => /imported by/.test(s.textContent ?? ""))!;
    expect(status).toHaveTextContent(
      "app/ Python, 5 files, imported by tests/ and web/, uses fastapi",
    );
    expect(
      screen.getByRole("button", { name: "Expand into files" }),
    ).toBeInTheDocument();
  });

  it("expands a folder into its files by changing the address", async () => {
    view();
    await userEvent.click(
      await screen.findByRole("button", { name: /^app\// }),
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Expand into files" }),
    );
    expect(replace).toHaveBeenCalledWith("/repos/3/graph?expand=app", {
      scroll: false,
    });
  });

  it("offers no expand for an external package, and Open file for a file", async () => {
    getGraph.mockResolvedValue({
      ...GRAPH,
      nodes: [
        folder("a.py", { id: "file:a.py", kind: "file", loc: 12 }),
        GRAPH.nodes[3],
      ],
      edges: [
        {
          source: "file:a.py",
          target: "external:fastapi",
          weight: 1,
          mutual: false,
        },
      ],
    });
    view();
    await userEvent.click(
      await screen.findByRole("button", { name: /fastapi external package/ }),
    );
    expect(
      screen.queryByRole("button", { name: "Expand into files" }),
    ).not.toBeInTheDocument();
    await userEvent.click(
      screen.getByRole("button", { name: /^a\.py Python, 12 lines/ }),
    );
    expect(screen.getByRole("link", { name: "Open file" })).toHaveAttribute(
      "href",
      "/repos/3/files?path=a.py",
    );
  });

  it("reads the settings from the address and shows collapse chips", async () => {
    search = "depth=2&external=1&expand=app";
    view();
    await screen.findByRole("button", { name: /^app\// });
    expect(getGraph).toHaveBeenCalledWith(3, {
      depth: 2,
      expand: ["app"],
      external: true,
    });
    expect(screen.getByLabelText("Folder depth")).toHaveValue("2");
    expect(
      screen.getByRole("checkbox", { name: "Show external packages" }),
    ).toBeChecked();
    await userEvent.click(screen.getByRole("button", { name: "Collapse app" }));
    expect(replace).toHaveBeenCalledWith("/repos/3/graph?depth=2&external=1", {
      scroll: false,
    });
  });

  it("changes depth and external packages through the address", async () => {
    view();
    await screen.findByRole("button", { name: /^app\// });
    await userEvent.selectOptions(screen.getByLabelText("Folder depth"), "3");
    expect(replace).toHaveBeenLastCalledWith("/repos/3/graph?depth=3", {
      scroll: false,
    });
    await userEvent.click(
      screen.getByRole("checkbox", { name: "Show external packages" }),
    );
    expect(replace).toHaveBeenLastCalledWith("/repos/3/graph?external=1", {
      scroll: false,
    });
  });

  it("also gives the graph as a table", async () => {
    view();
    const table = await screen.findByRole("table", {
      name: "Dependencies as a table",
    });
    const row = within(table).getByRole("row", { name: /^app\//i });
    expect(row).toHaveTextContent("tests/ and web/");
    expect(row).toHaveTextContent("fastapi");
    expect(
      within(table).getByRole("row", { name: /^fastapi/ }),
    ).toHaveTextContent("external package");
  });

  it("explains a truncated graph and an empty one", async () => {
    getGraph.mockResolvedValue({ ...GRAPH, truncated: true });
    const first = view();
    expect(
      await screen.findByText("Only part of the graph is shown"),
    ).toBeInTheDocument();
    first.unmount();

    getGraph.mockResolvedValue({ ...GRAPH, nodes: [], edges: [] });
    view();
    expect(
      await screen.findByText(/No imports between folders were found/),
    ).toBeInTheDocument();
  });

  it("shows loading, then an error with retry", async () => {
    getGraph.mockRejectedValueOnce(
      new ApiError({ status: 500, code: "internal_error", message: "Down." }),
    );
    view();
    expect(
      screen.getByText("Loading the dependency graph"),
    ).toBeInTheDocument();
    expect(
      await screen.findByText("Could not load the dependency graph"),
    ).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(
      await screen.findByRole("button", { name: /^app\// }),
    ).toBeInTheDocument();
  });

  it("links between the two views, marking the current one", async () => {
    view();
    await screen.findByRole("button", { name: /^app\// });
    expect(screen.getByRole("link", { name: "Dependencies" })).toHaveAttribute(
      "aria-current",
      "page",
    );
    expect(screen.getByRole("link", { name: "Architecture" })).toHaveAttribute(
      "href",
      "/repos/3/graph?view=architecture",
    );
  });
});

describe("GraphView, architecture", () => {
  beforeEach(() => {
    search = "view=architecture";
  });
  const architecture = {
    repo_id: 3,
    source: "deterministic" as const,
    depth: 1,
    truncated: false,
    groups: [
      {
        id: "g1",
        path: "app",
        label: "Application",
        description: "The API.",
        files: 5,
        loc: 1200,
        languages: ["python"],
        key_files: [],
      },
      {
        id: "g2",
        path: "web",
        label: "Web",
        description: "The UI.",
        files: 4,
        loc: 800,
        languages: ["typescript"],
        key_files: [],
      },
    ],
    connections: [{ source: "g2", target: "g1", weight: 3, mutual: false }],
  };

  it("lists the groups and how they depend on each other", async () => {
    getArchitecture.mockResolvedValue(architecture);
    const { container } = view();
    const table = await screen.findByRole("table", { name: "Module groups" });
    expect(
      within(table).getByRole("row", { name: /Application/ }),
    ).toHaveTextContent("1,200");
    expect(screen.getByText("Web imports Application")).toBeInTheDocument();
    expect(
      screen.getByText(/come from folder names and counts/),
    ).toBeInTheDocument();
    expect(getGraph).not.toHaveBeenCalled();
    expect(await axeViolations(container)).toEqual([]);
  });

  it("says when groups do not depend on each other, and on an error offers retry", async () => {
    getArchitecture.mockRejectedValueOnce(
      new ApiError({ status: 500, code: "internal_error", message: "Down." }),
    );
    view();
    expect(
      await screen.findByText("Could not load the architecture"),
    ).toBeInTheDocument();
    getArchitecture.mockResolvedValue({ ...architecture, connections: [] });
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(
      await screen.findByText("These groups do not import each other."),
    ).toBeInTheDocument();
    await waitFor(() => expect(getArchitecture).toHaveBeenCalledTimes(2));
  });
});
