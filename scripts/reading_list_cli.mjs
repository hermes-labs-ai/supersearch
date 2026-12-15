// SuperSearch · Offline reading lists · Apache-2.0
// Build with scripts/build_reading_list.py to include the browser's comparison code.
import { webcrypto as crypto } from "node:crypto";
import { closeSync, constants, fstatSync, openSync, readSync, writeFileSync } from "node:fs";

// @include comparison

const help = `Usage: node reading-list.mjs RECEIPT [--query ID] [--provider NAME]
                             [--since EARLIER.json [--include-gaps]]
                             [--library CSL.json]... [--csl NEW.json]
       node reading-list.mjs --history BASELINE NEXT [NEXT ...]

History checks 2 to 32 receipts in order against a complete first run.
Use the same first query. Exit 1 if the latest run lost baseline coverage,
was incomplete or dropped results, 0 if clear, 2 for invalid input.
History prints JSON only. It accepts no reading-list options.

Review a full web, search or batch receipt offline. Inputs are UTF-8 JSON
files up to 4 MiB each. The summary omits titles, URLs and query text.

  --query ID       Match q0 for single search, a web query ID or a batch number.
  --provider NAME  Use a provider key in this receipt, such as arxiv or github.
  --since FILE     Exclude URLs seen in an earlier receipt for the same first query.
  --include-gaps   With --since, allow candidates with gaps in earlier coverage.
                   These references carry a warning. Check both receipts first.
  --library FILE   Exclude URLs from a CSL JSON array. Repeat for prior lists
                   and additions (up to 32 files, 16 MiB total). [] is valid.
  --csl NEW_FILE   Write the remaining titles and URLs to a new CSL JSON file.
                   Review the candidates before citing or sharing them.

Filters must match the same observation. Partial or limited searches can
omit results. Exit 0 on success, 2 on error, 3 if either run was unavailable,
4 for earlier coverage gaps needing review. Only exit 0 can export a list.
This command never runs a search.`;

function input(path, reserve) {
  const fd = openSync(path, constants.O_RDONLY | constants.O_NONBLOCK);
  try {
    const info = fstatSync(fd);
    check(info.isFile() && info.size > 0 && info.size <= 4 * 1024 * 1024);
    if (reserve) reserve(info.size);
    const bytes = Buffer.alloc(info.size + 1);
    let n = 0;
    while (n < bytes.length) {
      const size = readSync(fd, bytes, n, bytes.length - n);
      if (!size) break;
      n += size;
    }
    check(n === info.size);
    return JSON.parse(new TextDecoder("utf-8", {fatal:true}).decode(bytes.subarray(0, n)));
  } finally {
    closeSync(fd);
  }
}

function options(args) {
  const flags = new Map(), libraries = [];
  for (let i = 0; i < args.length; i++) {
    const name = args[i];
    check(!flags.has(name));
    if (name === "--include-gaps") {
      flags.set(name, true);
      continue;
    }
    check(["--query", "--provider", "--library", "--csl", "--since"].includes(name));
    const value = args[++i];
    check(value && !value.startsWith("-"));
    if (name === "--library") libraries.push(value);
    else flags.set(name, value);
  }
  check(!flags.has("--include-gaps") || flags.has("--since"));
  return {flags, libraries};
}

async function main([path, ...args]) {
  if (path === "--help" && !args.length) return console.log(help);
  if (path === "--history") {
    check(args.length >= 2 && args.length <= 32 && args.every(file => file && !file.startsWith("-")));
    const history = coverageHistory(args.map(file => historySnapshot(input(file))));
    if (history.latest_affected) process.exitCode = 1;
    return console.log(JSON.stringify(history));
  }
  check(path && !path.startsWith("-"));
  const {flags, libraries} = options(args);
  const query = flags.get("--query"), provider = flags.get("--provider");
  const run = readRun(input(path));
  const {mode, status, limited} = run.summary;
  const queries = [...run.queries.values()];
  check(!query || queries.some(q => String(q.id) === query));
  check(!provider || queries.some(q => q.sources.has(provider)));
  const earlier = flags.has("--since") ? readRun(input(flags.get("--since"))) : null;
  if (earlier) check(run.query === earlier.query);
  let index;
  if (libraries.length) {
    const reserve = libraryBudget(libraries.length);
    for (const file of libraries) index = libraryIndex(input(file, reserve), index);
  }
  const rows = rowsForReview(run);
  const filtered = rows.filter(row => matches(row, query, provider));
  const unique = new Map();
  let unusable = 0, duplicates = 0;
  for (const row of filtered) {
    const url = referenceUrl(row.url);
    if (!url) unusable++;
    else if (!unique.has(url)) unique.set(url, row);
    else {
      duplicates++;
      if (earlier) {
        // Keep the first title, but test coverage across every matching
        // observation of the normalized URL, regardless of result order.
        const first = unique.get(url);
        first.observations.push(...row.observations);
        first.sources = [...new Set([...first.sources, ...row.sources])];
      }
    }
  }
  // The entire earlier run is evidence of a prior sighting, even if the
  // result came from a different query or provider. Count each URL once.
  let seen = 0;
  if (earlier) {
    for (const raw of earlier.urls) {
      if (unique.delete(referenceUrl(raw))) seen++;
    }
  }
  const candidates = [...unique.values()].filter(row => !index || libraryMatch(row, index) === "new");
  const report = {
    mode, status, limited, results: rows.length, filtered: filtered.length, unusable, duplicates,
    matched: unique.size - candidates.length, candidates: candidates.length,
    library: index ? {urls: index.urls.size, skipped: index.skipped, duplicates: index.duplicates} : null,
    csl_written: false
  };
  if (earlier) {
    const hasGap = coverageGapFor(run, earlier, query, provider);
    for (const row of candidates) row.coverageGap = hasGap(row);
    const {mode, status, limited} = earlier.summary;
    report.since = {mode, status, limited, seen, coverage_gaps: candidates.filter(row => row.coverageGap).length};
  }
  if (status === "unavailable" || earlier?.summary.status === "unavailable") {
    process.exitCode = 3;
  } else if (report.since?.coverage_gaps && !flags.has("--include-gaps")) {
    process.exitCode = 4;
  } else if (flags.has("--csl")) {
    const list = candidates.length ? await readingList(candidates) : [];
    writeFileSync(flags.get("--csl"), JSON.stringify(list, null, 2) + "\n", {flag: "wx", mode: 0o600});
    report.csl_written = true;
  }
  console.log(JSON.stringify(report));
}

main(process.argv.slice(2)).catch(() => {
  console.error(process.argv[2] === "--history" ?
    "Cannot compare history. Use 2 to 32 full receipts with a complete baseline and the same first query." :
    "Cannot prepare reading list. Check the receipt, filters, library and new output path. Use --help for usage.");
  process.exitCode = 2;
});
