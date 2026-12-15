// Exercise the actual portable download outside the checkout, with saved files only.
import assert from "node:assert/strict";
import { execFileSync, spawnSync } from "node:child_process";
import { existsSync, mkdtempSync, readFileSync, rmSync, statSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test, { after, before } from "node:test";
import { fileURLToPath } from "node:url";

const root = fileURLToPath(new URL("../", import.meta.url));
const work = mkdtempSync(join(tmpdir(), "reading-list-"));
const build = join(root, "scripts/build_reading_list.py");
const app = join(work, "download", "reading-list.mjs");
const recorded = mode => join(root, "product_evaluation/results/live-final", `Q2.${mode}.json`);
const serial = recorded("serial"), parallel = recorded("parallel");
const read = name => JSON.parse(readFileSync(join(work, name), "utf8"));
const save = (name, data) => writeFileSync(join(work, name), JSON.stringify(data));
const options = { cwd: work, encoding: "utf8", timeout: 15000 };

after(() => rmSync(work, { recursive: true }));
before(() => execFileSync("python3", ["-I", "-S", build, "download"], options));

function invoke(code, ...args) {
  const { status, stdout, stderr } = spawnSync(process.execPath, [app, ...args], options);
  assert.equal(status, code, stderr);
  assert.doesNotMatch(stdout + stderr, /PRIVATE|SQLite|https?:\/\/|ConnectTimeout|\.mjs:\d/);
  if (code === 2) {
    assert.equal(stdout, "");
    assert.ok(stderr.trim());
    return;
  }
  assert.equal(stderr, "");
  return JSON.parse(stdout);
}

test("the SQLite serial list excludes nine known URLs from the parallel run", () => {
  const first = invoke(0, serial, "--csl", "earlier.json");
  assert.equal(first.status, "partial");
  assert.equal(first.candidates, 9);
  const earlier = read("earlier.json");
  assert.equal(earlier.length, 9);
  assert.ok(earlier.every(item => /incomplete/i.test(item.note)));
  const result = invoke(0, parallel, "--library", "earlier.json", "--csl", "new papers.json");
  assert.deepEqual(result, {
    mode: "search", status: "ok", limited: false, results: 12, filtered: 12, unusable: 0,
    matched: 9, duplicates: 0, candidates: 3, library: { urls: 9, skipped: 0, duplicates: 0 },
    csl_written: true,
  });
  const papers = read("new papers.json");
  if (process.platform !== "win32") {
    assert.equal(statSync(join(work, "new papers.json")).mode & 0o077, 0);
  }
  const receipt = JSON.parse(readFileSync(parallel, "utf8"));
  assert.deepEqual(papers.map(p => p.URL), receipt.results.slice(9).map(r => r.url));
  assert.deepEqual(read("earlier.json"), earlier);
  const preview = invoke(0, parallel, "--query", "q0", "--provider", "arxiv");
  assert.deepEqual(preview, { ...result, filtered: 3, library: null, matched: 0, csl_written: false });
});

function search(urls, name = "ddg") {
  const results = urls.map((url, i) => ({ rank: i + 1, url, title: "PRIVATE title", sources: [name] }));
  return {
    schema_version: "supersearch.search.v1", query: "PRIVATE " + name, status: urls.length ? "ok" : "no_results",
    execution: { mode: "parallel", deadline_seconds: 5, deadline_enforced: true },
    sources: [{ name, result_count: urls.length, status: "completed", diagnostics: [] }],
    results, result_count: results.length,
  };
}

test("history reports every arXiv failure on the SQLite query and records recovery once", () => {
  const args = ["--history", parallel, serial, serial];
  const provider = { id: "q0", name: "arxiv" };
  const clean = { mode: "search", status: "ok", limited: false, urls: 12, losses: [], recoveries: [] };
  const outage = {
    ...clean, status: "partial", urls: 9, losses: [{ ...provider, reason: "failed" }],
  };
  const report = invoke(1, ...args);
  assert.deepEqual(report, {
    tracked: 4, affected_runs: 2, latest_affected: true,
    runs: [{ run: 1, ...clean }, { run: 2, ...outage }, { run: 3, ...outage }],
  });
  assert.deepEqual(invoke(0, ...args, parallel, parallel), {
    ...report, latest_affected: false,
    runs: [...report.runs, { run: 4, ...clean, recoveries: [provider] }, { run: 5, ...clean }],
  });
});

test("history tracks zero-hit queries by text and keeps baseline IDs through plan changes", () => {
  function plan(file, angles, stopped) {
    const queries = angles.map((angle, i) => {
      const query = "PRIVATE " + angle;
      if (angle === stopped) return { id: i + 1, query, status: "not_started", receipt: null };
      const receipt = { ...search([]), query };
      return { id: i + 1, query, status: receipt.status, receipt };
    });
    save(file, {
      schema_version: "supersearch.batch.v1", deadline_seconds: 5, queries,
      status: stopped ? "unavailable" : "no_results", result_count: 0, results: [],
    });
  }
  plan("original.json", ["base", "alpha", "beta"]);
  plan("short.json", ["base", "beta"]);
  plan("stopped.json", ["base", "beta", "alpha"], "alpha");
  plan("reordered.json", ["base", "beta", "alpha"]);
  const args = ["--history", "original.json", "short.json"];
  const missing = invoke(1, ...args);
  assert.equal(missing.runs[1].status, "no_results");
  const provider = { id: 2, name: "ddg" };
  assert.deepEqual(missing.runs[1].losses, [{ ...provider, reason: "query_removed" }]);
  assert.equal(invoke(1, ...args, "stopped.json").runs[2].status, "unavailable");
  const report = invoke(0, ...args, "stopped.json", "reordered.json");
  assert.equal(report.tracked, 3);
  assert.equal(report.affected_runs, 2);
  assert.deepEqual(report.runs[2].losses, [{ ...provider, reason: "not_started" }]);
  assert.deepEqual(report.runs[3].recoveries, [provider]);
  assert.deepEqual(report.runs[3].losses, []);
});

test("history distinguishes silent omission from a new provider failing", () => {
  const latest = search(["https://example.org/PRIVATE"]);
  save("one-source.json", latest);
  latest.sources.push({ name: "hn", status: "completed", result_count: 0, diagnostics: [] });
  save("two-sources.json", latest);
  const omitted = invoke(1, "--history", "two-sources.json", "one-source.json");
  assert.deepEqual(omitted.runs[1].losses, [{ id: "q0", name: "hn", reason: "omitted" }]);
  latest.status = "partial";
  latest.sources[1].status = "failed";
  save("new-failure.json", latest);
  const failure = invoke(1, "--history", "one-source.json", "new-failure.json");
  assert.deepEqual(failure.runs[1].losses, []);
  assert.equal(failure.latest_affected, true);
});

test("history bounds each receipt and rejects invalid inputs without a partial report", () => {
  const files = Array(32).fill(parallel);
  assert.equal(invoke(0, "--history", ...files).runs.length, 32);
  const data = readFileSync(parallel, "utf8");
  const full = data + " ".repeat(4 * 1024 * 1024 - Buffer.byteLength(data));
  writeFileSync(join(work, "full.json"), full);
  assert.equal(invoke(0, "--history", ...Array(5).fill("full.json")).affected_runs, 0);
  writeFileSync(join(work, "oversize.json"), full + " ");
  const other = JSON.parse(data);
  save("unrelated.json", { ...other, query: other.query.toLowerCase() });
  save("malformed.json", { ...other, result_count: 0 });
  for (const args of [
    [parallel], [...files, parallel], [serial, parallel], [parallel, serial, "unrelated.json"],
    [parallel, "oversize.json"], [parallel, "malformed.json"], [parallel, parallel, "--query", "q0"],
    [parallel, parallel, "--csl", "blocked.json"],
  ]) invoke(2, "--history", ...args);
  assert.equal(existsSync(join(work, "blocked.json")), false);
});

test("the SQLite run flags three recovered arXiv papers and marks them on explicit export", () => {
  const args = [parallel, "--since", serial];
  const preview = invoke(4, ...args);
  assert.deepEqual(preview, {
    mode: "search", status: "ok", limited: false, results: 12, filtered: 12, unusable: 0,
    matched: 0, duplicates: 0, candidates: 3, library: null, csl_written: false,
    since: { mode: "search", status: "partial", limited: false, seen: 9, coverage_gaps: 3 },
  });
  const file = "recovered.json";
  assert.deepEqual(invoke(4, ...args, "--csl", file), preview);
  assert.equal(existsSync(join(work, file)), false);
  assert.deepEqual(invoke(0, ...args, "--include-gaps", "--csl", file),
    { ...preview, csl_written: true });
  const papers = read(file);
  const latest = JSON.parse(readFileSync(parallel, "utf8"));
  assert.deepEqual(papers.map(p => p.URL), latest.results.slice(9).map(r => r.url));
  assert.ok(papers.every(p => p.note.includes("Earlier coverage gap.")));
  const known = invoke(0, ...args, "--library", file);
  assert.deepEqual([known.matched, known.candidates, known.since.coverage_gaps], [3, 0, 0]);
});

test("prior matches span providers and take precedence over library matches", () => {
  const url = "https://example.org/PRIVATE";
  const prior = search(["HTTPS://EXAMPLE.ORG:443/PRIVATE"], "hn");
  prior.query = "PRIVATE ddg";
  prior.sources.push({ name: "ddg", status: "completed", result_count: 0, diagnostics: [] });
  save("prior.json", prior);
  save("latest.json", search([url, url + "#part", url + "/saved"]));
  save("overlap.json", [{ URL: url }, { URL: url + "/saved" }]);
  const result = invoke(0, "latest.json", "--provider", "ddg", "--since", "prior.json",
    "--library", "overlap.json", "--csl", "fresh.json");
  assert.deepEqual([result.since.seen, result.matched, result.candidates, result.since.coverage_gaps],
    [1, 1, 1, 0]);
  const [item] = read("fresh.json");
  assert.equal(item.URL, url + "#part");
  assert.doesNotMatch(item.note, /Earlier coverage gap/);
});

test("coverage follows all observations of a normalized URL regardless of result order", () => {
  save("zero.json", search([]));
  const data = search(["HTTPS://EXAMPLE.ORG:443/PRIVATE", "https://example.org/PRIVATE"]);
  data.sources[0].result_count = 1;
  data.sources.push({ name: "hn", status: "completed", result_count: 1, diagnostics: [] });
  data.results[0].sources = ["hn"];
  for (const rows of [data.results, [...data.results].reverse()]) {
    const results = rows.map((row, i) => ({ ...row, rank: i + 1 }));
    save("aliases.json", { ...data, results });
    const path = `alias-${results[0].sources[0]}.json`;
    const result = invoke(0, "aliases.json", "--since", "zero.json", "--csl", path);
    const [item] = read(path);
    assert.match(item.note, /Hacker News/);
    assert.match(item.note, /DuckDuckGo/);
    assert.deepEqual([result.duplicates, result.candidates, result.since.coverage_gaps], [1, 1, 0]);
  }
  const filtered = invoke(4, "aliases.json", "--since", "zero.json", "--provider", "hn");
  assert.equal(filtered.since.coverage_gaps, 1);
});

test("unavailable retrieval on either side prevents export even with --include-gaps", () => {
  const failed = search([]);
  failed.sources[0].status = "failed";
  failed.status = "unavailable";
  save("down.json", failed);
  save("up.json", search(["https://example.org/PRIVATE"]));
  for (const [later, earlier] of [["up.json", "down.json"], ["down.json", "up.json"]]) {
    const result = invoke(3, later, "--since", earlier, "--include-gaps", "--csl", "missing.json");
    assert.equal(result.csl_written, false);
    assert.equal(existsSync(join(work, "missing.json")), false);
  }
});

test("unusable URLs and normalized duplicates count separately from library matches", () => {
  const url = "https://example.org/PRIVATE";
  save("urls.json", search([url, "HTTPS://EXAMPLE.ORG:443/PRIVATE", "/PRIVATE", url + "#part"]));
  save("refs.json", [{ URL: url }, { URL: url }, { title: "PRIVATE" }]);
  assert.deepEqual(invoke(0, "urls.json", "--library", "refs.json", "--csl", "filtered.json"), {
    mode: "search", status: "ok", limited: false, results: 4, filtered: 4, unusable: 1,
    matched: 1, duplicates: 1, candidates: 1, library: { urls: 1, skipped: 1, duplicates: 1 },
    csl_written: true,
  });
  assert.deepEqual(read("filtered.json").map(item => item.URL), [url + "#part"]);
});

test("multiple libraries exclude the union of normalized URLs, including across exports", () => {
  const base = "https://example.org/PRIVATE";
  save("union.json", search([base, base + "/other", base + "#new"]));
  save("one.json", [{ URL: base }, { title: "PRIVATE" }]);
  save("two.json", [{ URL: "HTTPS://EXAMPLE.ORG:443/PRIVATE" }, { URL: base + "/other" }]);
  save("none.json", []);
  const empty = invoke(0, "union.json", "--library", "none.json");
  assert.deepEqual(empty, {
    ...invoke(0, "union.json"), library: { urls: 0, skipped: 0, duplicates: 0 },
  });
  const result = invoke(0, "union.json", "--library", "one.json", "--library", "none.json",
    "--library", "two.json", "--csl", "delta.json");
  assert.deepEqual(result, {
    ...empty, matched: 2, candidates: 1, library: { urls: 2, skipped: 1, duplicates: 1 },
    csl_written: true,
  });
  assert.deepEqual(read("delta.json").map(item => item.URL), [base + "#new"]);
});

test("a malformed final library prevents export even after a valid input", () => {
  save("first.json", [{ URL: "https://example.org/PRIVATE" }]);
  save("last.json", [{ URL: "https://example.org/PRIVATE" }, null]);
  invoke(2, parallel, "--library", "first.json", "--library", "last.json", "--csl", "partial.json");
  assert.equal(existsSync(join(work, "partial.json")), false);
});

test("library limits include 32 files and 16 MiB independently of the receipt", () => {
  const files = Array.from({ length: 33 }, (_, i) => `list-${i}.json`);
  const flags = n => files.slice(0, n).flatMap(name => ["--library", name]);
  for (const file of files) save(file, []);
  assert.equal(invoke(0, parallel, ...flags(32)).candidates, 12);
  invoke(2, parallel, ...flags(33));

  const full = "[]".padEnd(4 * 1024 * 1024);
  for (const file of files.slice(0, 4)) writeFileSync(join(work, file), full);
  assert.equal(invoke(0, parallel, ...flags(4)).candidates, 12);
  // Removing one byte and adding the next [] exceeds the combined limit by one.
  writeFileSync(join(work, files[3]), full.slice(0, -1));
  invoke(2, parallel, ...flags(5));
});

test("batch query and provider filters must match the same observation", () => {
  const url = "https://example.org/PRIVATE";
  const queries = ["ddg", "hn"].map((name, i) => {
    const receipt = search([url], name);
    return { id: i + 1, query: receipt.query, status: "ok", receipt };
  });
  const observations = queries.map(({ id, receipt }) =>
    ({ query_id: id, rank: 1, sources: receipt.results[0].sources }));
  save("batch.json", {
    schema_version: "supersearch.batch.v1", deadline_seconds: 10, queries, status: "ok",
    result_count: 1, results: [{ url, sources: ["ddg", "hn"], observations }],
  });
  assert.equal(invoke(0, "batch.json", "--query", "1", "--provider", "hn").candidates, 0);
  assert.equal(invoke(0, "batch.json", "--query", "2", "--provider", "hn").candidates, 1);
  // Only the first query had a completed provider before the shared URL appeared.
  save("first-query.json", search([]));
  const args = ["batch.json", "--since", "first-query.json"];
  assert.equal(invoke(0, ...args).since.coverage_gaps, 0);
  assert.equal(invoke(4, ...args, "--query", "2").since.coverage_gaps, 1);
  assert.equal(invoke(4, ...args, "--provider", "hn").since.coverage_gaps, 1);
});

test("a truncated web export keeps its usable result and marks the reference incomplete", () => {
  const query = "PRIVATE", schema = "hermes.supersearch.internal-retrieval.v1";
  const sources = [{ name: "hn", status: "ok", result_count: 2 }];
  const hit = { rank: 1, url: "https://example.org/PRIVATE", title: query, sources: ["hn"] };
  save("web.json", {
    schema_version: "hermes.supersearch.demo.search.v1", mode: "quick", no_llm: true, query, status: "ok",
    implementation: { receipt_schema: schema, distribution: "hermes-supersearch-internal-retrieval-subset" },
    query_plan: [{ id: "q0", query, status: "ok", sources }],
    receipts: [{ schema_version: schema, query, status: "ok", sources, result_count: 2, results: [hit],
      demo_response_limits: { truncated_fields: ["results[1].url_dropped"] } }],
    results: [{ ...hit, lenses: ["q0"] }],
    execution: { query_count: 1, planned_query_count: 1, source_request_count: 1,
      planned_source_request_count: 1, result_observation_count: 2, unique_url_count: 1 },
  });
  const result = invoke(0, "web.json", "--csl", "web-list.json");
  assert.equal(result.limited, true);
  assert.equal(result.results, 1);
  assert.match(read("web-list.json")[0].note, /incomplete/i);
  save("after-web.json", { ...search([hit.url + "/new"], "hn"), query });
  const later = invoke(4, "after-web.json", "--since", "web.json");
  assert.deepEqual(later.since, { mode: "quick", status: "ok", limited: true, seen: 0, coverage_gaps: 1 });
  const limited = invoke(1, "--history", "after-web.json", "web.json");
  assert.equal(limited.runs[1].limited, true);
  assert.deepEqual(limited.runs[1].losses, []);
  invoke(2, "--history", "web.json", "after-web.json");
});

test("a clean empty search can export an empty list while unavailable retrieval writes nothing", () => {
  const data = search([]);
  save("empty.json", data);
  assert.equal(invoke(0, "empty.json", "--csl", "empty-list.json").status, "no_results");
  assert.deepEqual(read("empty-list.json"), []);
  data.status = "unavailable";
  data.sources[0].status = "failed";
  save("failed.json", data);
  const result = invoke(3, "failed.json", "--csl", "failed-list.json");
  assert.equal(result.status, "unavailable");
  assert.equal(result.csl_written, false);
  assert.equal(existsSync(join(work, "failed-list.json")), false);
});

test("offline help describes all filters and file options", () => {
  const help = spawnSync(process.execPath, [app, "--help"], options);
  assert.equal(help.status, 0);
  const flags = ["--history", "--library", "--query", "--provider", "--csl", "--since", "--include-gaps"];
  for (const flag of flags) assert.ok(help.stdout.includes(flag));
});

test("invalid input never echoes file contents or overwrites output", () => {
  writeFileSync(join(work, "PRIVATE.json"), "PRIVATE malformed");
  save("large-library.json", [{ URL: "https://example.org/", title: "x".repeat(4 * 1024 * 1024) }]);
  writeFileSync(join(work, "large.json"), " ".repeat(4 * 1024 * 1024) + readFileSync(parallel, "utf8"));
  const wrong = JSON.parse(readFileSync(parallel, "utf8"));
  save("wrong-query.json", { ...wrong, query: wrong.query.toLowerCase() });
  save("bad.json", { ...search([]), result_count: 1 });
  for (const args of [
    ["PRIVATE.json"], ["large.json"], ["bad.json"], [parallel, "--library", "bad.json"],
    [parallel, "--since", "bad.json"], [parallel, "--since", "wrong-query.json"],
    [parallel, "--since", serial, "--since", parallel], [parallel, "--include-gaps"],
    [parallel, "--since", serial, "--include-gaps", "--include-gaps"],
    [parallel, "--library", "large-library.json"], [parallel, "--query", "q0", "--query", "q0"],
    [parallel, "--query", "PRIVATE"], [parallel, "--provider", "PRIVATE"], [parallel, "--PRIVATE"],
  ]) {
    invoke(2, ...args, "--csl", "unused.json");
    assert.equal(existsSync(join(work, "unused.json")), false);
  }
  invoke(2, parallel, "--since");
  invoke(2, parallel, "--csl");
  invoke(2, parallel, "--csl", "PRIVATE.json");
  assert.equal(readFileSync(join(work, "PRIVATE.json"), "utf8"), "PRIVATE malformed");
});
