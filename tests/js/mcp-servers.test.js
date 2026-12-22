import assert from "node:assert/strict";
import test from "node:test";

import {
  buildMcpServers,
  linesToMap,
  mapToLines,
  mcpRowsFromServers,
  splitList,
} from "../../templates/index/modules/mcp-servers.js";

test("env and header maps round-trip through line text", () => {
  const env = linesToMap("GITHUB_TOKEN=secret=value\nEMPTY=\n=missing", "=");
  assert.deepEqual(env, { GITHUB_TOKEN: "secret=value" });
  assert.equal(mapToLines({ A: "1", B: "2" }, "="), "A=1\nB=2");
  assert.equal(mapToLines({ Authorization: "Bearer x" }, ":"), "Authorization: Bearer x");
});

test("stdio rows build the server payload with args and allowlist", () => {
  const payload = buildMcpServers([
    {
      id: "github",
      label: "GitHub",
      transport: "stdio",
      enabled: true,
      command: "npx",
      argsText: "-y\nserver-github",
      url: "",
      envText: "GITHUB_TOKEN=••••••••",
      headersText: "",
      allowlistText: "list_issues, get_issue",
      timeout: 45,
    },
  ]);
  assert.deepEqual(payload.github, {
    label: "GitHub",
    transport: "stdio",
    enabled: true,
    command: "npx",
    args: ["-y", "server-github"],
    env: { GITHUB_TOKEN: "••••••••" },
    url: "",
    headers: {},
    tool_allowlist: ["list_issues", "get_issue"],
    timeout_seconds: 45,
  });
});

test("http rows keep only url and headers", () => {
  const payload = buildMcpServers([
    {
      id: "remote",
      label: "",
      transport: "http",
      enabled: false,
      command: "ignored",
      argsText: "ignored",
      url: "https://mcp.example/mcp",
      envText: "IGNORED=1",
      headersText: "Authorization: Bearer x",
      allowlistText: "",
      timeout: 30,
    },
  ]);
  assert.deepEqual(payload.remote, {
    label: "remote",
    transport: "http",
    enabled: false,
    command: "",
    args: [],
    env: {},
    url: "https://mcp.example/mcp",
    headers: { Authorization: "Bearer x" },
    tool_allowlist: [],
    timeout_seconds: 30,
  });
});

test("rows load from masked settings and rebuild the same payload", () => {
  const servers = {
    local: {
      label: "Local",
      transport: "stdio",
      command: "python3",
      args: ["server.py", "--token", "••••••••#2"],
      env: { TOKEN: "••••••••" },
      enabled: true,
      tool_allowlist: ["echo"],
      timeout_seconds: 30,
    },
  };
  const rows = mcpRowsFromServers(servers);
  assert.equal(rows.length, 1);
  assert.equal(rows[0].envText, "TOKEN=••••••••");
  assert.deepEqual(buildMcpServers(rows).local, {
    label: "Local",
    transport: "stdio",
    enabled: true,
    command: "python3",
    args: ["server.py", "--token", "••••••••#2"],
    env: { TOKEN: "••••••••" },
    url: "",
    headers: {},
    tool_allowlist: ["echo"],
    timeout_seconds: 30,
  });
  assert.deepEqual(splitList("a, b\nc"), ["a", "b", "c"]);
});
