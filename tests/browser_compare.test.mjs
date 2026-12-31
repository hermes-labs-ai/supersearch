// Run the exact comparison shipped in the downloadable HTML, without a DOM or network.
import assert from "node:assert/strict";
import { createHash, webcrypto } from "node:crypto";
import { readFileSync } from "node:fs";
import test from "node:test";
import { runInNewContext } from "node:vm";

const html = readFileSync(new URL("../public-demo/compare.html", import.meta.url), "utf8");
const [, script] = html.match(/<script id="comparison">([\s\S]*?)<\/script>/);
const {
  compareRuns, changedRows, readingList, inspectRun, reviewRows, matches, libraryIndex, libraryMatch,
  historySnapshot, coverageHistory,
} = runInNewContext(
  script + `
    ({ compareRuns, changedRows, readingList, inspectRun, reviewRows, matches,
       libraryIndex, libraryMatch, historySnapshot, coverageHistory })
  `,
  { URL, TextEncoder, crypto: webcrypto },
);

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

// Give each query one hit, then merge exact URL matches as the browser producer does.
function withHits(angles, paths, hn) {
  const data = run({ lenses: angles, hn });
  const merged = new Map();
  for (const [i, receipt] of data.receipts.entries()) {
    const url = "https://example.org/" + paths[i];
    const result = { ...receipt.results[0], url, title: "Candidate " + paths[i] };
    receipt.results = [result];
    if (!merged.has(url)) {
      merged.set(url, { ...result, rank: merged.size + 1, lenses: [], default_visible: true });
    }
    merged.get(url).lenses.push(data.query_plan[i].id);
  }
  data.results = [...merged.values()];
  data.execution.unique_url_count = merged.size;
  return data;
}

test("local review attributes changed URLs by query text and keeps reports private", () => {
  const before = withHits(["old", "beta", "alpha"], ["same", "gone", "first", "first"]);
  const after = withHits(
    ["alpha", "new", "beta", "extra"], ["same", "first/", "new", "both", "both"],
  );
  after.results[2].default_visible = false;
  const report = compare(before, after);
  assert.deepEqual(report.urls, { shared: 1, added: 3, removed: 2 });
  const rows = structuredClone(changedRows(before, after));
  const summary = rows.map(row => [
    new URL(row.url).pathname.slice(1), row.direction, row.origin,
    row.lenses, row.lower, row.coverageGap,
  ]).sort();
  assert.deepEqual(summary, [
    ["both", "added", "mixed", ["q3", "q4"], false, false],
    ["first", "removed", "shared", ["q2", "q3"], false, false],
    ["first/", "added", "shared", ["q1"], false, false],
    ["gone", "removed", "different", ["q1"], false, true],
    ["new", "added", "different", ["q2"], true, true],
  ]);
  assert.ok(rows.every(row => !row.incomplete && row.sources.join() === "ddg"));
  assert.deepEqual(compare(before, after), report);
  assert.doesNotMatch(JSON.stringify(report), /example\.org|Candidate/);
});

function truncatedRun() {
  const after = withHits([], ["added"]);
  const receipt = after.receipts[0];
  after.execution.result_observation_count = receipt.result_count = 2;
  after.query_plan[0].sources[0].result_count = receipt.sources[0].result_count = 2;
  receipt.demo_response_limits.truncated_fields = ["results[1].url_dropped"];
  return after;
}

test("omissions mark only the affected side even if both runs report ok", () => {
  const after = truncatedRun();
  const before = run();
  assert.equal(compare(before, after).limited, true);
  const review = changedRows(before, after);
  assert.equal(review.find(row => row.direction === "added").incomplete, true);
  assert.equal(review.find(row => row.direction === "removed").incomplete, false);
  for (const rows of [review, changedRows(after, before)]) {
    assert.equal(rows.find(row => row.url === before.results[0].url).coverageGap, true);
    assert.equal(rows.find(row => row.url === after.results[0].url).coverageGap, false);
  }
});

test("CSL export uses only selected URLs and matches stable browser reading list IDs", async () => {
  const after = withHits(lenses, ["selected", "unselected", "selected"], "timed_out");
  const changed = changedRows(run(), after);
  const pick = changed.find(row => row.url.endsWith("/selected"));
  assert.equal(pick.incomplete, true);
  const first = { ...pick, title: "<b>Review</b>\nitem", url: "HTTPS://EXAMPLE.ORG:443/selected" };
  const entries = await readingList([first, pick]);
  assert.equal(entries.length, 1);
  const [entry] = entries;
  assert.equal(entry.type, "webpage");
  assert.equal(entry.URL, pick.url);
  assert.equal(entry.id, "ss-" + createHash("sha256").update(pick.url).digest("hex").slice(0, 32));
  assert.doesNotMatch(entry.title, /[<>\n]/);
  assert.match(entry.title, /Review.*item/);
  assert.match(entry.note, /DuckDuckGo/);
  assert.match(entry.note, /incomplete/i);
  assert.match(entry.note, /Verify page metadata before citing/);
  assert.doesNotMatch(JSON.stringify(entries), /PRIVATE|unselected/);
});

test("invalid selections cannot produce a partial reading list", async () => {
  const [pick] = changedRows(run({ dropped: true }), run());
  await assert.rejects(readingList([]));
  for (const url of ["file:///example", "https://user@example.org", "https://ex\tample.org/"]) {
    await assert.rejects(readingList([pick, { ...pick, url }]));
  }
});

function recorded(mode) {
  const path = "../product_evaluation/results/live-final/Q2." + mode + ".json";
  return JSON.parse(readFileSync(new URL(path, import.meta.url), "utf8"));
}

test("recorded CLI serial and parallel searches expose the three added arXiv papers locally", () => {
  const serial = recorded("serial"), parallel = recorded("parallel");
  const report = compare(serial, parallel);
  assert.equal(report.before.mode, "search");
  assert.equal(report.before.execution, "serial");
  assert.equal(report.after.execution, "parallel");
  assert.equal(report.before.enforced, false);
  assert.equal(report.after.enforced, true);
  assert.equal(report.after.deadline, 12);
  assert.deepEqual(report.urls, { shared: 9, added: 3, removed: 0 });
  assert.deepEqual(report.losses, []);
  assert.deepEqual(compare(parallel, serial).losses, [{ id: "q0", name: "arxiv" }]);
  assert.doesNotMatch(JSON.stringify(report), /SQLite|https:|ConnectTimeout/);
  const rows = structuredClone(changedRows(serial, parallel));
  assert.deepEqual(rows.map(row => row.url), parallel.results.slice(9).map(row => row.url));
  assert.ok(rows.every(row => row.direction === "added" && row.sources.join() === "arxiv"));
});

test("recovered arXiv papers retain the opposite coverage caveat in CSL", async () => {
  const serial = recorded("serial"), parallel = recorded("parallel");
  for (const [before, after, side] of [
    [serial, parallel, "Earlier"], [parallel, serial, "Later"],
  ]) {
    const rows = changedRows(before, after);
    assert.equal(rows.length, 3);
    assert.ok(rows.every(row => row.coverageGap === true && !row.incomplete));
    const entries = await readingList(rows);
    assert.equal(entries.length, 3);
    for (const entry of entries) {
      assert.ok(entry.note.includes(side + " coverage gap."));
      assert.doesNotMatch(entry.note, /incomplete/);
    }
  }
});

function cli(query = "PRIVATE original") {
  return {
    ...recorded("parallel"), query, result_count: 1,
    sources: [{ name: "ddg", status: "completed", result_count: 1, diagnostics: [] }],
    results: [{ ...run().receipts[0].results[0], url: "https://example.org/PRIVATE-cli" }],
  };
}

test("CLI providers keep completed zeroes, degraded hits and diagnostics separate", () => {
  const names = [
    "ddg", "hn", "github", "arxiv", "semantic_scholar", "twitter", "x", "searxng",
    "marginalia", "wiby", "qwant", "ecosia", "startpage", "eurlex", "lexology",
    "ssrn", "github_deep", "opencorp", "edgar",
  ];
  const after = cli();
  after.sources = names.map(name => ({
    name, status: "completed", result_count: Number(name === "ddg"), diagnostics: [],
  }));
  after.status = "partial";
  Object.assign(after.sources[0], { status: "degraded", diagnostics: ["PRIVATE warning"] });
  const report = compare(run(), after);
  assert.deepEqual(report.losses, [{ id: "q0", name: "ddg" }]);
  const providers = report.queries[0].providers;
  assert.deepEqual(providers.map(p => p.name).sort(), names.sort());
  assert.deepEqual(providers.find(p => p.name === "ddg").current, { status: "degraded", hits: 1 });
  assert.equal(compare(after, run()).losses.length, names.length - 2);

  // A degraded provider can also have no hits, if its empty answer came with a message.
  Object.assign(after, { status: "unavailable", result_count: 0, results: [] });
  after.sources[0].result_count = 0;
  const empty = compare(run(), after);
  assert.deepEqual(empty.losses, [{ id: "q0", name: "ddg" }]);
  assert.deepEqual(empty.queries[0].providers.find(p => p.name === "ddg").current, { status: "degraded", hits: 0 });
});

// Two angles found the same URL. The batch deadline left the last one unstarted.
function batch() {
  const queries = ["PRIVATE original", ...lenses].map((query, i) => ({
    id: i + 1, query, status: i === 2 ? "not_started" : "ok", receipt: i === 2 ? null : cli(query),
  }));
  const observations = [1, 2].map(query_id => ({ query_id, rank: 1, sources: ["ddg"] }));
  return {
    schema_version: "supersearch.batch.v1", deadline_seconds: 15, duration_ms: 15000,
    status: "partial", queries, result_count: 1,
    results: [{ ...queries[0].receipt.results[0], score: 2 / 61, observations }],
  };
}

test("batch IDs survive matching reordered web queries and reviewing fused results", () => {
  const before = run({ hn: null, lenses: [...lenses].reverse() }), after = batch();
  const report = compare(before, after);
  assert.equal(report.after.mode, "batch");
  assert.equal(report.before.perQuery, 5);
  assert.equal(report.before.deadline, 38);
  assert.equal(report.after.deadline, 15);
  assert.deepEqual(report.queries.map(q => [q.beforeId, q.afterId]), [["q0", 1], ["q1", 3], ["q2", 2]]);
  assert.deepEqual(report.losses, [{ id: 3, name: "ddg" }]);
  assert.deepEqual(compare(after, before).losses, []);
  const [added] = structuredClone(changedRows(before, after));
  assert.deepEqual(added.lenses, [1, 2]);
  assert.equal(added.origin, "shared");
  assert.equal(added.incomplete, true);
  assert.equal(compare(cli(), after).urls.shared, 1);
});

test("reject unrelated CLI queries and inconsistent nested counts, URLs and provenance", () => {
  for (const change of [
    b => { b.schema_version = "supersearch.batch-coverage.v1"; },
    b => { b.queries[0].query = b.queries[0].receipt.query = "PRIVATE different"; },
    b => { b.queries[0].receipt.query = "PRIVATE mismatch"; },
    b => { b.queries[0].receipt.schema_version = "supersearch.search.v2"; },
    b => { b.queries[0].receipt.sources[0].result_count = 0; },
    b => { b.queries[0].receipt.sources[0].status = "failed"; },
    b => { b.queries[0].receipt.sources.push({ name: "PRIVATE provider", status: "completed", result_count: 0 }); },
    b => { b.queries[0].receipt.execution.deadline_seconds = 0; },
    b => { b.queries[0].receipt.result_count++; },
    b => { b.queries[1].id = 1; },
    b => { b.queries[2].receipt = cli(lenses[1]); },
    b => { b.results[0].url += "/PRIVATE"; },
    b => { b.results[0].observations.pop(); },
    b => { b.results[0].observations[0].query_id = 2; },
    b => { b.results[0].observations[0].rank++; },
    b => { b.results[0].observations[0].sources = ["hn"]; },
  ]) {
    const after = batch();
    change(after);
    assert.throws(() => compareRuns(cli(), after), error => !error.message.includes("PRIVATE"));
  }
});

test("one saved search keeps result order and titles local while reporting provider counts", () => {
  const parallel = recorded("parallel"), serial = recorded("serial");
  const rows = structuredClone(reviewRows(parallel));
  assert.deepEqual(rows.map(r => [r.url, r.title]), parallel.results.map(r => [r.url, r.title]));
  const papers = rows.filter(r => matches(r, "q0", "arxiv"));
  assert.equal(papers.length, 3);
  assert.ok(papers.every(r => !r.incomplete && r.sources.join() === "arxiv"));
  const earlier = reviewRows(serial);
  assert.equal(earlier.length, 9);
  assert.ok(earlier.every(r => r.incomplete && !matches(r, "", "arxiv")));
  const report = structuredClone(inspectRun(serial));
  assert.doesNotMatch(JSON.stringify(report), /SQLite|https:|ConnectTimeout/);
  assert.deepEqual(report.queries[0].providers.find(p => p.name === "arxiv"),
    { name: "arxiv", status: "failed", hits: 0 });
});

test("reordered queries distinguish completed, skipped and unrelated failures", async () => {
  const browser = withHits([...lenses].reverse(), ["root", "beta", "alpha"], "failed");
  const rows = changedRows(batch(), browser).filter(row => row.direction === "added");
  assert.deepEqual(Array.from(rows, row => [row.lenses[0], row.coverageGap]), [
    ["q0", false], ["q1", true], ["q2", false],
  ]);
  const [root] = await readingList(rows);
  assert.match(root.note, /incomplete/);
  assert.doesNotMatch(root.note, /coverage gap/i);
});

function mixedBatch() {
  const data = batch(), second = data.queries[1].receipt;
  second.sources[0].name = "hn";
  second.results[0].sources = ["hn"];
  data.results[0].sources = ["ddg", "hn"];
  data.results[0].observations[1].sources = ["hn"];
  return data;
}

test("a completed provider on the wrong query cannot explain a missing URL", () => {
  const earlier = mixedBatch(), later = mixedBatch();
  // Earlier searched HN on the root and DDG on alpha. Later did the opposite.
  for (const [i, name] of ["hn", "ddg"].entries()) {
    const receipt = earlier.queries[i].receipt;
    receipt.sources[0].name = name;
    receipt.results[0].sources = [name];
    receipt.results[0].url = earlier.results[0].url = "https://example.org/old";
    earlier.results[0].observations[i].sources = [name];
  }
  assert.deepEqual(Array.from(changedRows(earlier, later), r => r.coverageGap), [true, true]);
  const extra = { name: "hn", status: "completed", result_count: 0, diagnostics: [] };
  earlier.queries[1].receipt.sources.push(extra);
  assert.deepEqual(Array.from(changedRows(earlier, later), r => r.coverageGap), [false, true]);
});

test("combined filters must match the same observation of a fused URL", () => {
  const data = mixedBatch();
  const report = structuredClone(inspectRun(data));
  assert.doesNotMatch(JSON.stringify(report), /PRIVATE/);
  assert.deepEqual(report.queries[2], { id: 3, status: "not_started", providers: [] });
  const rows = structuredClone(reviewRows(data));
  assert.equal(rows.length, 1);
  const [row] = rows;
  assert.deepEqual(row.lenses, [1, 2]);
  assert.deepEqual(row.observations, [{ id: 1, sources: ["ddg"] }, { id: 2, sources: ["hn"] }]);
  for (const pair of [["", ""], ["", "hn"], ["1", ""], ["1", "ddg"], ["2", "hn"]]) {
    assert.ok(matches(row, ...pair));
  }
  for (const pair of [["1", "hn"], ["2", "ddg"], ["3", ""], ["", "github"]]) {
    assert.equal(matches(row, ...pair), false);
  }
});

test("single-file review distinguishes empty searches from truncated browser exports", () => {
  const empty = cli();
  empty.sources[0].result_count = 0;
  Object.assign(empty, { status: "no_results", results: [], result_count: 0 });
  const dropped = run({ dropped: true });
  assert.equal(inspectRun(empty).summary.limited, false);
  assert.equal(inspectRun(dropped).summary.limited, true);
  for (const file of [empty, dropped]) assert.equal(reviewRows(file).length, 0);
  const retained = truncatedRun();
  retained.results[0].default_visible = false;
  const [row] = reviewRows(retained);
  assert.ok(row.lower && row.incomplete && matches(row, "q0", "ddg"));
  assert.doesNotMatch(JSON.stringify(inspectRun(retained)), /PRIVATE/);
});

test("library matching normalizes web URLs while preserving queries and fragments", () => {
  const link = "https://example.org/p?q=1#top";
  const library = libraryIndex([
    { URL: "HTTPS://EXAMPLE.ORG:443/p?q=1#top" }, { URL: link }, { URL: "HTTP://EXAMPLE.ORG:80" },
    {}, { url: link }, { URL: [link] }, { URL: "file:///tmp" }, { URL: "/p" },
    { URL: "https://u@example.org/" },
  ]);
  assert.deepEqual([...library.urls].sort(), ["http://example.org/", link]);
  assert.equal(library.duplicates, 1);
  assert.equal(library.skipped, 6);
  for (const url of [link, "http://EXAMPLE.ORG:80"]) {
    assert.equal(libraryMatch({ url }, library), "known");
  }
  for (const url of [link.split("#")[0], link.replace("?q=1", "?q=2"), "https://example.org/"]) {
    assert.equal(libraryMatch({ url }, library), "new");
  }
  for (const url of ["", "/relative", "mailto:test@example.org", "https://example.org/bad path"]) {
    assert.equal(libraryMatch({ url }, library), "unavailable");
  }
});

test("empty and overlapping additions preserve earlier matches and count repeats", () => {
  const first = { URL: "https://example.org/" };
  const library = libraryIndex([first]);
  libraryIndex([], library);
  libraryIndex([{ URL: "https://EXAMPLE.org:443" }], library);
  libraryIndex([first, {}, { URL: first.URL + "#new" }], library);
  assert.deepEqual([...library.urls], [first.URL, first.URL + "#new"]);
  assert.equal(library.duplicates, 2);
  assert.equal(library.skipped, 1);
  assert.throws(() => libraryIndex([{}], library));
});

test("invalid or unusable libraries fail without echoing records", () => {
  const item = { URL: "https://example.org/PRIVATE" };
  const invalid = [null, item, [{}], [{ URL: "PRIVATE" }], [item, null], [item, []], [item, "PRIVATE"]];
  for (const data of invalid) {
    assert.throws(() => libraryIndex(data), error => !error.message.includes("PRIVATE"));
  }
});

test("URL-only matches keep library metadata out of reports and new references", async () => {
  const runFile = withHits(lenses, ["known", "fresh", "known"]);
  const rows = reviewRows(runFile);
  const [known, fresh] = await readingList(rows);
  const library = libraryIndex([{
    ...fresh, URL: known.URL, sources: rows[1].sources, author: [{ literal: "PRIVATE author" }],
  }]);
  assert.equal(libraryMatch(rows[0], library), "known");
  assert.equal(libraryMatch({ ...rows[1], id: fresh.id }, library), "new");
  const exported = await readingList(rows.filter(row => libraryMatch(row, library) === "new"));
  assert.deepEqual([...exported], [fresh]);
  assert.equal(libraryMatch(rows[1], libraryIndex(exported)), "known");
  assert.doesNotMatch(JSON.stringify([inspectRun(runFile), compare(run(), runFile)]),
    /PRIVATE|example\.org|Candidate|ss-[0-9a-f]{32}/);
});

function history(...raws) {
  const report = JSON.stringify(coverageHistory(raws.map(historySnapshot)));
  assert.doesNotMatch(report, /PRIVATE|SQLite|https:|ConnectTimeout|example\.org/);
  return JSON.parse(report);
}

test("history tracks completed zero-hit providers and reports each recovery only once", () => {
  const report = history(run(), run({ hn: null }), run({ hn: "busy" }), run(), run());
  assert.equal(report.tracked, 2);
  assert.equal(report.affected_runs, 2);
  assert.equal(report.latest_affected, false);
  assert.deepEqual(report.runs[0], {
    run: 1, mode: "quick", status: "ok", limited: false, urls: 1, losses: [], recoveries: [],
  });
  const hn = { id: "q0", name: "hn" };
  assert.deepEqual(report.runs.map(r => r.losses), [
    [], [{ ...hn, reason: "omitted" }], [{ ...hn, reason: "busy" }], [], [],
  ]);
  assert.deepEqual(report.runs.map(r => r.recoveries), [[], [], [], [hn], []]);
});

test("history preserves baseline IDs across reordered, unstarted and removed queries", () => {
  const first = run({ lenses: [...lenses].reverse(), hn: null });
  const report = history(first, batch(), cli(), run({ lenses, hn: null }));
  assert.equal(report.tracked, 3);
  assert.equal(report.affected_runs, 2);
  const [, skipped, removed, restored] = report.runs;
  const beta = { id: "q1", name: "ddg" }, alpha = { id: "q2", name: "ddg" };
  assert.deepEqual(skipped.losses, [{ ...beta, reason: "not_started" }]);
  assert.deepEqual(removed.losses, [beta, alpha].map(q => ({ ...q, reason: "query_removed" })));
  assert.deepEqual(restored.losses, []);
  assert.deepEqual(restored.recoveries, [beta, alpha]);
});

test("history keeps batch IDs and distinguishes the same provider across queries", () => {
  const first = mixedBatch();
  first.queries.pop(); // Leave only the two completed queries.
  first.status = "ok";
  const report = history(first, run({ lenses }), first);
  // HN completed on the root in run two, but the baseline used it on the second query.
  assert.deepEqual(report.runs[1].losses, [{ id: 2, name: "hn", reason: "omitted" }]);
  assert.deepEqual(report.runs[2].recoveries, [{ id: 2, name: "hn" }]);
});

test("limited or partial runs count even when every tracked provider completed", () => {
  const report = history(cli(), truncatedRun(), run({ hn: "failed" }));
  assert.equal(report.affected_runs, 2);
  assert.equal(report.latest_affected, true);
  assert.deepEqual(report.runs.map(r => [r.status, r.limited, r.losses]), [
    ["ok", false, []], ["ok", true, []], ["partial", false, []],
  ]);
});

test("recorded arXiv outage and recovery preserve URL counts without disclosing results", () => {
  const parallel = recorded("parallel");
  const report = history(parallel, recorded("serial"), parallel);
  const arxiv = { id: "q0", name: "arxiv" };
  assert.deepEqual(report.runs.map(r => r.urls), [12, 9, 12]);
  assert.deepEqual(report.runs[1].losses, [{ ...arxiv, reason: "failed" }]);
  assert.deepEqual(report.runs[2].recoveries, [arxiv]);
});

test("history requires two to 32 comparable runs and a complete, untruncated baseline", () => {
  const empty = cli();
  empty.sources[0].result_count = 0;
  Object.assign(empty, { status: "no_results", results: [], result_count: 0 });
  const full = history(empty, ...Array(31).fill(cli()));
  assert.equal(full.runs[31].run, 32);
  assert.equal(full.affected_runs, 0);
  const failed = structuredClone(empty);
  failed.status = "unavailable";
  failed.sources[0].status = "failed";
  const outage = history(empty, failed);
  assert.equal(outage.latest_affected, true);
  assert.deepEqual(outage.runs[1].losses, [{ id: "q0", name: "ddg", reason: "failed" }]);
  for (const inputs of [
    [], [run()], Array(33).fill(run()), [run(), run(), cli("PRIVATE ORIGINAL")],
    [failed, empty], [run({ hn: "failed" }), run()],
    [truncatedRun(), run()], [run({ dropped: true }), run()],
  ]) {
    assert.throws(() => coverageHistory(inputs.map(historySnapshot)),
      err => err.name === "Error" && !err.message.includes("PRIVATE"));
  }
});
