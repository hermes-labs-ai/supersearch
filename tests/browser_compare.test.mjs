// Run the exact comparison shipped in the downloadable HTML, without a DOM or network.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { runInNewContext } from "node:vm";

const html = readFileSync(new URL("../public-demo/compare.html", import.meta.url), "utf8");
const [, script] = html.match(/<script id="comparison">([\s\S]*?)<\/script>/);
const compareRuns = runInNewContext(script + "\ncompareRuns", { URL });

function compare(before, after) {
  const report = JSON.stringify(compareRuns(before, after));
  assert.doesNotMatch(report, /PRIVATE/);
  return JSON.parse(report);
}

// Each angle shares a URL. HN completed with no hits, so dropping it changes no URL.
function run({ hn = "no_results", lenses = [], stopped = false, dropped = false } = {}) {
  const query = "PRIVATE original";
  const schema = "hermes.supersearch.internal-retrieval.v1";
  const url = "https://example.org/PRIVATE";
  const result = { rank: 1, url, sources: ["ddg"], title: query, snippet: query, score: null };
  const receipts = [];
  const query_plan = [query, ...lenses].map((text, i) => {
    const id = "q" + i;
    const status = stopped && i ? (i === 1 ? "failed" : "not_run")
      : !i && hn && hn !== "no_results" ? "partial" : "ok";
    const state = status === "failed" ? "unknown" : status === "not_run" ? "not_run" : "ok";
    const sources = [{ name: "ddg", status: state, result_count: Number(state === "ok") }];
    if (!i && hn) sources.push({ name: "hn", status: hn, result_count: 0 });
    if (state === "ok") {
      receipts.push({
        schema_version: schema, query: text, status, sources: structuredClone(sources),
        result_count: 1, results: dropped ? [] : [result],
        demo_response_limits: { truncated_fields: dropped ? ["results[0].url_dropped"] : [] },
      });
    }
    return { id, query: text, label: "PRIVATE label", status, sources };
  });
  const results = dropped ? [] : [{
    ...result, default_visible: true,
    lenses: query_plan.slice(0, receipts.length).map(row => row.id),
  }];
  return {
    schema_version: "hermes.supersearch.demo.search.v1", query, no_llm: true,
    implementation: {
      distribution: "hermes-supersearch-internal-retrieval-subset", receipt_schema: schema,
      version: "test", source_file_hashes: { "sources.py": "a".repeat(64) },
    },
    mode: lenses.length ? "coverage" : "quick",
    status: query_plan.some(row => row.status !== "ok") ? "partial" : dropped ? "no_results" : "ok",
    query_plan, receipts, results,
    execution: {
      query_count: receipts.length, planned_query_count: query_plan.length,
      source_request_count: receipts.length + Number(!!hn),
      planned_source_request_count: query_plan.length + Number(!!hn),
      result_observation_count: receipts.length, unique_url_count: results.length,
      unique_host_count: results.length, max_per_source: 4,
      per_query_deadline_seconds: 5, run_deadline_seconds: 38,
    },
  };
}

test("completed zero-hit sources can disappear without changing status or URLs", () => {
  const report = compare(run(), run({ hn: null }));
  assert.equal(report.before.status, "ok");
  assert.equal(report.after.status, "ok");
  assert.deepEqual(report.urls, { shared: 1, added: 0, removed: 0 });
  assert.deepEqual(report.losses, [{ id: "q0", name: "hn" }]);
  assert.equal(report.limited, false);
  for (const hn of ["failed", "busy", "timed_out"]) {
    assert.deepEqual(compare(run(), run({ hn })).losses, report.losses);
    assert.deepEqual(compare(run({ hn }), run()).losses, []);
  }
});

test("a completed provider returning zero hits is distinct from a failed one", () => {
  const empty = run({ hn: null });
  empty.status = "no_results";
  empty.results = [];
  Object.assign(empty.execution, {
    result_observation_count: 0, unique_url_count: 0, unique_host_count: 0,
  });
  Object.assign(empty.receipts[0], { results: [], result_count: 0 });
  for (const row of [empty.receipts[0], empty.query_plan[0]]) {
    row.status = "no_results";
    Object.assign(row.sources[0], { status: "no_results", result_count: 0 });
  }
  assert.deepEqual(compare(run({ hn: null }), empty).losses, []);
  const failed = structuredClone(empty);
  failed.status = "unavailable";
  for (const row of [failed.receipts[0], failed.query_plan[0]]) {
    row.status = "unavailable";
    row.sources[0].status = "failed";
  }
  assert.deepEqual(compare(empty, failed).losses, [{ id: "q0", name: "ddg" }]);
});

const lenses = ["PRIVATE alpha", "PRIVATE beta"];
test("match by literal query across modes and reordering, not by row number", () => {
  const ids = report => report.queries.map(q => [q.beforeId, q.afterId]).sort();
  const coverage = run({ lenses });
  assert.deepEqual(ids(compare(run(), coverage)), [[null, "q1"], [null, "q2"], ["q0", "q0"]]);
  const quick = compare(coverage, run());
  assert.deepEqual(ids(quick), [["q0", "q0"], ["q1", null], ["q2", null]]);
  assert.deepEqual(quick.losses, []);
  const reversed = compare(coverage, run({ lenses: [...lenses].reverse() }));
  assert.deepEqual(ids(reversed), [["q0", "q0"], ["q1", "q2"], ["q2", "q1"]]);
  assert.deepEqual(reversed.losses, []);
});

test("failed and skipped angles in the same plan lose prior completions", () => {
  const report = compare(run({ lenses }), run({ lenses, stopped: true }));
  assert.deepEqual(report.losses, [{ id: "q1", name: "ddg" }, { id: "q2", name: "ddg" }]);
});

test("flag URL drops and compare only retained records", () => {
  const dropped = run({ dropped: true });
  const report = compare(run(), dropped);
  assert.equal(report.limited, true);
  assert.deepEqual(report.urls, { shared: 0, added: 0, removed: 1 });
  assert.deepEqual(compare(dropped, run()).urls, { shared: 0, added: 1, removed: 0 });
});

test("reject unrelated or inconsistent inputs without revealing their contents", () => {
  for (const change of [
    r => { r.schema_version = "supersearch.search.v1"; },
    r => { r.query = r.query_plan[0].query = r.receipts[0].query = "PRIVATE unrelated"; },
    r => { r.receipts[0].query = "PRIVATE unrelated"; },
    r => { r.query_plan[0].id = "PRIVATE"; },
    r => { r.query_plan[0].sources[0].result_count = 0; },
    r => { r.receipts[0].result_count++; },
    r => { r.receipts[0].sources[0].name = "PRIVATE provider"; },
    r => { r.results[0].lenses = ["q1"]; },
    r => { r.results[0].sources = ["hn"]; },
    r => { r.execution.unique_url_count++; },
    r => { r.results[0].url = "https://example.org/PRIVATE-other"; },
  ]) {
    const after = run();
    change(after);
    assert.throws(() => compareRuns(run(), after), error =>
      error.name === "Error" && !error.message.includes("PRIVATE"));
  }
});
