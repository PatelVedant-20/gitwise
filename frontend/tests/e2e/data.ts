import type {
  Analysis,
  ChatHistory,
  Graph,
  Architecture,
  RepoListItem,
  Summary,
  Tree,
} from "@/lib/api/types";

const minutesAgo = (m: number) =>
  new Date(Date.now() - m * 60_000).toISOString();

export function repo(over: Partial<RepoListItem> = {}): RepoListItem {
  const id = over.id ?? 3;
  return {
    id,
    owner: "example",
    name: "sample",
    default_branch: "main",
    commit_sha: "a1b2c3d4e5f6",
    status: "ready",
    size_kb: 120,
    file_count: 14,
    indexed_at: minutesAgo(5),
    created_at: minutesAgo(10),
    job: {
      id: id * 10,
      repo_id: id,
      stage: "done",
      progress: 100,
      error_code: null,
      error: null,
      too_large: false,
    },
    chunk_count: 31,
    languages: ["python", "typescript"],
    description:
      "Order-pricing service with a Python API and a TypeScript client.",
    ...over,
  };
}

export const summary: Summary = {
  repo_id: 3,
  status: "ready",
  overview:
    "A small order-pricing service. The Python backend in `app/` calculates order totals with tax and coupon discounts.",
  stack: {
    languages: [
      { name: "python", loc: 300, share: 0.75 },
      { name: "typescript", loc: 100, share: 0.25 },
    ],
    frameworks: [{ name: "fastapi", version: null, source: "pyproject.toml" }],
    tools: [{ name: "pytest", version: null, source: "pyproject.toml" }],
    manifests: ["pyproject.toml"],
  },
  run_steps: [
    {
      label: "Install",
      command: "pip install -r requirements.txt",
      source: "requirements.txt",
    },
  ],
  generated_at: null,
} as Summary;

export const architecture: Architecture = {
  repo_id: 3,
  generated_at: null,
  source: "deterministic",
  depth: 1,
  truncated: false,
  connections: [
    { source: "folder:web", target: "folder:app", weight: 3, mutual: false },
  ],
  groups: [
    {
      id: "folder:app",
      path: "app",
      label: "Backend",
      description: "Handles orders and pricing.",
      files: 5,
      loc: 300,
      languages: ["python"],
      key_files: ["app/service.py", "app/models.py"],
    },
    {
      id: "folder:web",
      path: "web",
      label: "Web client",
      description: "The UI.",
      files: 3,
      loc: 100,
      languages: ["typescript"],
      key_files: ["web/api.ts"],
    },
  ],
} as Architecture;

const file = (path: string, language = "python") => ({
  name: path.split("/").pop()!,
  path,
  kind: "file" as const,
  loc: 20,
  language,
});
const dir = (path: string, children: ReturnType<typeof file>[]) => ({
  name: path.split("/").pop()!,
  path,
  kind: "dir" as const,
  loc: 40,
  children,
});
export const tree: Tree = {
  repo_id: 3,
  file_count: 5,
  root: {
    name: "",
    path: "",
    kind: "dir",
    loc: 0,
    children: [
      dir("app", [file("app/models.py"), file("app/service.py")]),
      dir("web", [file("web/api.ts", "typescript")]),
      file("README.md", "markdown"),
    ],
  },
} as Tree;

/** 19 lines; the order_total function is lines 8 to 13, as in the design. */
export const SERVICE_PY = [
  "from decimal import Decimal",
  "from app.models import Order, Item",
  "",
  "",
  "TAX_RATE = Decimal('0.18')",
  "",
  "",
  "def order_total(order: Order) -> Decimal:",
  '    """Sum item prices, then apply discount and tax."""',
  "    subtotal = sum(i.price * i.qty for i in order.items)",
  "    discount = apply_discount(order, subtotal)",
  "    taxed = (subtotal - discount) * (1 + TAX_RATE)",
  "    return taxed.quantize(Decimal('0.01'))",
  "",
  "",
  "def apply_discount(order, subtotal):",
  "    if order.coupon is None:",
  "        return Decimal('0')",
  "    return subtotal * order.coupon.rate",
].join("\n");

export const graph: Graph = {
  depth: 1,
  expanded: [],
  truncated: false,
  nodes: [
    {
      id: "folder:app",
      kind: "folder",
      label: "app",
      path: "app",
      files: 5,
      loc: 300,
      max_ccn: null,
      language: "python",
      internal_edges: 2,
    },
    {
      id: "folder:web",
      kind: "folder",
      label: "web",
      path: "web",
      files: 4,
      loc: 100,
      max_ccn: null,
      language: "typescript",
      internal_edges: 0,
    },
    {
      id: "folder:tests",
      kind: "folder",
      label: "tests",
      path: "tests",
      files: 1,
      loc: 40,
      max_ccn: null,
      language: "python",
      internal_edges: 0,
    },
    {
      id: "external:fastapi",
      kind: "external",
      label: "fastapi",
      path: null,
      files: 0,
      loc: 0,
      max_ccn: null,
      language: null,
      internal_edges: 0,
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
} as Graph;

export const analysis: Analysis = {
  repo_id: 3,
  run: { state: "done", started_at: minutesAgo(6), finished_at: minutesAgo(5) },
  commit_insights: {
    window_weeks: 12,
    weekly: Array.from({ length: 12 }, (_, i) => ({
      week_start: `2026-02-${String(i + 1).padStart(2, "0")}`,
      commits: [1, 3, 2, 5, 6, 4, 7, 8, 5, 7, 9, 6][i],
    })),
    total_commits: 120,
    last_activity: minutesAgo(60),
    folders: [],
    file_churn: {},
    churn_window_days: 90,
    sampled_commits: 100,
    partial: true,
  },
  complexity: {
    thresholds: { function_ccn: 15, file_lines: 800 },
    files_total: 14,
    files_measured: 14,
    max_ccn: 23,
    average_max_ccn: 9,
    flagged_total: 1,
    flagged: [
      {
        path: "app/service.py",
        loc: 900,
        max_ccn: 23,
        reasons: ["complex_function", "large_file"],
      },
    ],
  },
  hotspots: {
    churn_window_days: 90,
    churn_available: true,
    sampled_commits: 100,
    partial: true,
    hotspots: [
      {
        path: "app/service.py",
        churn: 5,
        max_ccn: 23,
        churn_norm: 1,
        complexity_norm: 1,
        score: 1,
      },
      {
        path: "web/api.ts",
        churn: 2,
        max_ccn: 9,
        churn_norm: 0.3,
        complexity_norm: 0.4,
        score: 0.16,
      },
    ],
  },
  risk: {
    dependencies: [
      {
        name: "requests",
        ecosystem: "pypi",
        manifest: "pyproject.toml",
        spec: "==2.0.0",
        declared: "2.0.0",
        latest: "4.1.0",
        status: "outdated",
        majors_behind: 2,
      },
    ],
    dependencies_total: 1,
    outdated_total: 1,
    untested_folders: [{ folder: "web", source_files: 4, loc: 300 }],
    untested_total: 1,
    secrets: [{ path: "app/config.py", line: 7, type: "generic_secret" }],
    secrets_total: 1,
  },
  updated_at: { risk: minutesAgo(5) },
  notes: { "hotspot:app/service.py": "Pricing logic lives here." },
} as Analysis;

export const sessions = {
  items: [
    {
      id: 8,
      title: "Order totals",
      created_at: minutesAgo(9),
      last_message_at: minutesAgo(8),
    },
    {
      id: 9,
      title: "API client",
      created_at: minutesAgo(30),
      last_message_at: minutesAgo(29),
    },
  ],
  total: 2,
  limit: 50,
  offset: 0,
};

export const history: ChatHistory = {
  session: sessions.items[0],
  messages: [
    {
      id: 1,
      role: "user",
      content: "How is an order total calculated?",
      citations: [],
      created_at: minutesAgo(9),
    },
    {
      id: 2,
      role: "assistant",
      content:
        "An order total is computed in `order_total`. It sums each item's price times quantity [app/service.py:L8-L13].",
      citations: [{ path: "app/service.py", start_line: 8, end_line: 13 }],
      created_at: minutesAgo(8),
    },
  ],
} as ChatHistory;
