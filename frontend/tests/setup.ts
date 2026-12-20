import "@testing-library/jest-dom/vitest";
import { cleanup, configure } from "@testing-library/react";
import { afterEach } from "vitest";

// The default wait of 1 s is enough on a quiet machine, but a run with coverage on, or a busy
// CI worker, can take longer to render a large view and run its accessibility check. Waiting
// longer never makes a passing test slower: a query returns as soon as it finds its element.
configure({ asyncUtilTimeout: 5000 });

afterEach(cleanup);
