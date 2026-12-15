// SuperSearch · Offline reading lists · Apache-2.0
// Build with scripts/build_reading_list.py to include the browser's comparison code.
import { webcrypto as crypto } from "node:crypto";
import { closeSync, constants, fstatSync, openSync, readSync, writeFileSync } from "node:fs";

// @include comparison

const help = `Usage: node reading-list.mjs RECEIPT [--query ID] [--provider NAME]
                             [--library CSL.json]... [--csl NEW.json]

Review a full web, search or batch receipt offline. Inputs are UTF-8 JSON
files up to 4 MiB each. The summary omits titles, URLs and query text.

  --query ID       Match q0 for single search, a web query ID or a batch number.
  --provider NAME  Use a provider key in this receipt, such as arxiv or github.
  --library FILE   Exclude URLs from a CSL JSON array. Repeat for prior lists
                   and additions (up to 32 files, 16 MiB total). [] is valid.
  --csl NEW_FILE   Write the remaining titles and URLs to a new CSL JSON file.
                   Review the candidates before citing or sharing them.

Filters must match the same observation. Partial or limited searches can
omit results. Exit 0 for a valid review, 2 on error, 3 for unavailable
retrieval (summary only). This command never runs a search.`;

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
  for (let i = 0; i < args.length; i += 2) {
    const name = args[i], value = args[i + 1];
    check(["--query", "--provider", "--library", "--csl"].includes(name));
    check(value && !value.startsWith("-") && !flags.has(name));
    if (name === "--library") libraries.push(value);
    else flags.set(name, value);
  }
  return {flags, libraries};
}

async function main([path, ...args]) {
  if (path === "--help" && !args.length) return console.log(help);
  check(path && !path.startsWith("-"));
  const {flags, libraries} = options(args);
  const query = flags.get("--query"), provider = flags.get("--provider");
  const receipt = input(path);
  const {summary: {mode, status, limited}, queries} = inspectRun(receipt);
  check(!query || queries.some(q => String(q.id) === query));
  check(!provider || queries.some(q => q.providers.some(p => p.name === provider)));
  let index;
  if (libraries.length) {
    const reserve = libraryBudget(libraries.length);
    for (const file of libraries) index = libraryIndex(input(file, reserve), index);
  }
  const rows = reviewRows(receipt);
  const filtered = rows.filter(row => matches(row, query, provider));
  const unique = new Map();
  let unusable = 0, duplicates = 0;
  for (const row of filtered) {
    const url = referenceUrl(row.url);
    if (!url) unusable++;
    else if (unique.has(url)) duplicates++;
    else unique.set(url, row);
  }
  const candidates = [...unique.values()].filter(row => !index || libraryMatch(row, index) === "new");
  const report = {
    mode, status, limited, results: rows.length, filtered: filtered.length, unusable, duplicates,
    matched: unique.size - candidates.length, candidates: candidates.length,
    library: index ? {urls: index.urls.size, skipped: index.skipped, duplicates: index.duplicates} : null,
    csl_written: false
  };
  if (status === "unavailable") {
    process.exitCode = 3;
  } else if (flags.has("--csl")) {
    const list = candidates.length ? await readingList(candidates) : [];
    writeFileSync(flags.get("--csl"), JSON.stringify(list, null, 2) + "\n", {flag: "wx", mode: 0o600});
    report.csl_written = true;
  }
  console.log(JSON.stringify(report));
}

main(process.argv.slice(2)).catch(() => {
  console.error("Cannot prepare reading list. Check the receipt, filters, library and new output path. Use --help for usage.");
  process.exitCode = 2;
});
