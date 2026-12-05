/*
 * kiriwake Jest test environment: records which source lines each test executed.
 *
 * It wraps the project's own test environment (KIRIWAKE_JEST_BASE_ENV: "node",
 * "jsdom", or a module name) and, around every test, diffs the statement counters that
 * Jest's istanbul instrumentation keeps in `global.__coverage__`. Requires
 * `--coverage --coverageProvider=babel` (set by `kiriwake collect`). Writes one JSON file
 * per test file into KIRIWAKE_JEST_OUT.
 */
"use strict";
const fs = require("fs");
const path = require("path");
const crypto = require("crypto");

function loadBase() {
  const base = process.env.KIRIWAKE_JEST_BASE_ENV || "node";
  const name = base === "node" ? "jest-environment-node" : base === "jsdom" ? "jest-environment-jsdom" : base;
  const searchPaths = [process.env.KIRIWAKE_ROOT || process.cwd(), process.cwd(), __dirname];
  let resolved;
  try {
    resolved = require.resolve(name, { paths: searchPaths });
  } catch (e) {
    // jest-environment-node is a dependency of jest itself; look next to jest.
    const jestDir = path.dirname(require.resolve("jest/package.json", { paths: searchPaths }));
    resolved = require.resolve(name, { paths: [jestDir, path.join(jestDir, "..")] });
  }
  const mod = require(resolved);
  return mod.TestEnvironment || mod.default || mod;
}

const Base = loadBase();

function testId(test, rel) {
  const names = [];
  let t = test;
  while (t) {
    if (t.name && t.name !== "ROOT_DESCRIBE_BLOCK") names.unshift(t.name);
    t = t.parent;
  }
  return `${rel}::${names.join(" > ")}`;
}

class KiriwakeEnvironment extends Base {
  constructor(config, context) {
    super(config, context);
    const project = config.projectConfig || config;
    this.kwRoot = process.env.KIRIWAKE_ROOT || project.rootDir || process.cwd();
    this.kwTestPath = context.testPath;
    this.kwRecords = [];
    this.kwSnap = null;
  }

  kwCounters() {
    const cov = this.global.__coverage__ || {};
    const snap = {};
    for (const f of Object.keys(cov)) snap[f] = Object.assign({}, cov[f].s);
    return snap;
  }

  kwRecord(event, outcome) {
    const rel = path.relative(this.kwRoot, this.kwTestPath).split(path.sep).join("/");
    const rec = { id: testId(event.test, rel), outcome, lines: {} };
    if (outcome !== "skipped") {
      const cov = this.global.__coverage__ || {};
      for (const f of Object.keys(cov)) {
        const before = (this.kwSnap && this.kwSnap[f]) || {};
        const d = cov[f];
        const hit = new Set();
        for (const sid of Object.keys(d.s)) {
          if (d.s[sid] > (before[sid] || 0)) {
            const loc = d.statementMap[sid];
            if (loc && loc.start) hit.add(loc.start.line);
          }
        }
        if (hit.size) rec.lines[f] = Array.from(hit);
      }
      if (typeof event.test.duration === "number") rec.duration = event.test.duration / 1000;
    }
    this.kwRecords.push(rec);
  }

  async handleTestEvent(event, state) {
    if (super.handleTestEvent) await super.handleTestEvent(event, state);
    if (event.name === "test_start") {
      this.kwSnap = this.kwCounters();
    } else if (event.name === "test_done") {
      this.kwRecord(event, event.test.errors && event.test.errors.length ? "failed" : "passed");
    } else if (event.name === "test_skip" || event.name === "test_todo") {
      this.kwRecord(event, "skipped");
    }
  }

  async teardown() {
    const out = process.env.KIRIWAKE_JEST_OUT;
    if (out) {
      const cov = this.global.__coverage__ || {};
      const executable = {};
      for (const f of Object.keys(cov)) {
        const lines = new Set();
        for (const sid of Object.keys(cov[f].statementMap)) lines.add(cov[f].statementMap[sid].start.line);
        executable[f] = Array.from(lines);
      }
      const name = crypto.createHash("sha1").update(this.kwTestPath).digest("hex").slice(0, 16);
      fs.mkdirSync(out, { recursive: true });
      fs.writeFileSync(path.join(out, `${name}.json`),
        JSON.stringify({ testPath: this.kwTestPath, records: this.kwRecords, executable }));
    }
    await super.teardown();
  }
}

module.exports = KiriwakeEnvironment;
