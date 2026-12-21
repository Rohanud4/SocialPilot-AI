const { test } = require("node:test");
const assert = require("node:assert/strict");
const ts = require("typescript");
const fs = require("node:fs");
const path = require("node:path");
const React = require("react");
const { renderToStaticMarkup } = require("react-dom/server");
const root = path.resolve(__dirname, "../src");
function load(file) {
  const module = {};
  const source = fs.readFileSync(file, "utf8");
  const compiled = ts.transpileModule(source, {
    fileName: file,
    compilerOptions: {
      jsx: ts.JsxEmit.ReactJSX,
      module: ts.ModuleKind.CommonJS,
      target: ts.ScriptTarget.ES2022,
    },
  });
  function resolve(key) {
    if (!key.startsWith(".") && !key.startsWith("@/")) return require(key);
    const base = key.startsWith("@/")
      ? path.join(root, key.slice(2))
      : path.resolve(path.dirname(file), key);
    return load(fs.existsSync(base + ".tsx") ? base + ".tsx" : base + ".ts");
  }
  new Function("exports", "require", compiled.outputText)(module, resolve);
  return module;
}
const { Directory } = load(path.join(root, "components/directory.tsx"));
for (const mode of ["contacts", "leads"])
  test(mode + " directory renders without an Inbox composer", () => {
    for (const admin of [true, false]) {
      const html = renderToStaticMarkup(
        React.createElement(Directory, {
          mode,
          data: { admin, departments: [] },
          search: "",
        }),
      );
      assert.ok(
        html.includes(mode === "contacts" ? "Customer Contacts" : "Leads"),
      );
      assert.equal(html.includes("Export CSV"), admin);
      assert.ok(
        html.includes('type="date"') &&
          html.includes("All departments") &&
          html.includes("Next"),
      );
      assert.ok(!html.includes("Take over") && !html.includes("Send reply"));
    }
  });

test("Contact card separates intake from lead stage", () => {
  const { ContactCard } = load(path.join(root, "components/directory.tsx"));
  for (const code of ["", "LD-000001"]) {
    const v = {
      name: "Example",
      platform: "Instagram",
      phone: "+12025550123",
      intake: code ? "Completed" : "Awaiting consent",
      product: "Solar Camera",
      intent: "Sales",
      team: "Sales",
      code,
      consent: code ? "yes" : "unknown",
    };
    const html = renderToStaticMarkup(
      React.createElement(ContactCard, { v, open: () => {} }),
    );
    for (const item of [
      v.phone,
      v.intake,
      v.product,
      "Copy number",
      "Details",
      v.code,
    ])
      assert.ok(html.includes(item));
    assert.equal(html.includes("Lead ID"), !!code);
    assert.ok(!html.includes("No lead"));
  }
});
