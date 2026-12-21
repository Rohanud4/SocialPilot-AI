const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const { test } = require("node:test");
const ts = require("typescript");
const client = {};
const source = readFileSync(require.resolve("../src/lib/client.ts"), "utf8");
const compiled = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
});
const delays = [];
let respond;
new Function("exports", "fetch", "setTimeout", compiled.outputText)(
  client,
  (...args) => respond(...args),
  (fn, delay) => {
    delays.push(delay);
    return setTimeout(fn, 5);
  },
);

test("IST uses a fixed offset, including across midnight", () => {
  const now = Date.parse("2026-12-17T18:29:00Z");
  assert.equal(client.scheduleUTC("2026-12-18T00:01", now), "2026-12-17T18:31:00.000Z");
  assert.throws(() => client.scheduleUTC("2026-12-17T23:59", now), /future/);
  assert.throws(() => client.scheduleUTC("bad-time", now), /valid date/);
  assert.equal(client.scheduleUTC("", now), "");
});

test("media and submission requests have separate deadlines", async () => {
  respond = (_, { signal }) => new Promise((_, reject) =>
    signal.addEventListener("abort", () => reject(signal.reason)));
  await assert.rejects(client.api("media", new FormData()), /Upload not confirmed/);
  await assert.rejects(client.api("posts", {}), /Check Scheduled Posts/);
  assert.deepEqual(delays.slice(-2), [120000, 25000]);
});

test("upload size, API validation and connection errors are readable", async () => {
  respond = () => new Response("", {status:413});
  await assert.rejects(client.api("media", new FormData()), /100 MB/);
  respond = () => Response.json({detail:[{loc:["body","title"],msg:"too long"}]}, {status:422});
  await assert.rejects(client.api("posts", {}), /title.*too long/);
  respond = () => { throw new TypeError("network"); };
  await assert.rejects(client.api("posts", {}), /Connection interrupted/);
});
