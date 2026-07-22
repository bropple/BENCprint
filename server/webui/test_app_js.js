/* Tests the browser client's generated-panel logic against the SAME fixtures
   gui/test_gui_logic.py uses for build_dynamic_payload.

   The two clients mirror each other by hand, and neither one holds the schema -
   the server does. So the risk worth testing is that they disagree about what a
   declared field turns into. These fixtures are duplicated deliberately: if a
   change makes the two builders diverge, one of the two suites fails.

   app.js is a plain browser script, so it's evaluated in a vm context with a
   DOM stub small enough to read. Run:  node webui/test_app_js.js
   (Optional - it needs node. The Python suites don't.) */

"use strict";
const fs = require("fs");
const path = require("path");
const vm = require("vm");
const assert = require("assert");

let failures = 0;
function check(cond, msg) {
  if (cond) { console.log("ok:", msg); }
  else { console.log("FAIL:", msg); failures++; }
}

// ---------- the smallest DOM that app.js actually uses ----------
function mkEl(tag) {
  const el = {
    tagName: tag, children: [], style: {}, dataset: {},
    className: "", textContent: "", value: "", type: "", title: "",
    placeholder: "", rows: 0, checked: false, disabled: false,
    classList: { add() {}, remove() {}, toggle() {}, contains: () => false },
    listeners: {},
    append(...kids) { this.children.push(...kids); },
    remove() {},
    addEventListener(name, fn) { this.listeners[name] = fn; },
    querySelectorAll: () => [],
    focus() {},
  };
  Object.defineProperty(el, "innerHTML", {
    get() { return ""; },
    set() { this.children.length = 0; },
  });
  Object.defineProperty(el, "options", {
    get() { return this.children.filter((c) => c.tagName === "option"); },
  });
  return el;
}

const byId = {};
const document = {
  createElement: mkEl,
  createTextNode: (t) => ({ text: t }),
  getElementById(id) { return (byId[id] = byId[id] || mkEl("div")); },
  addEventListener() {},   // swallows DOMContentLoaded, so init() never runs
  body: mkEl("body"),
  querySelectorAll: () => [],
};

// A minimal localStorage stub, so the remembered-defaults code has somewhere to
// persist. Backed by a plain object we can inspect from the test.
const _store = {};
const localStorage = {
  getItem: (k) => (k in _store ? _store[k] : null),
  setItem: (k, v) => { _store[k] = String(v); },
  removeItem: (k) => { delete _store[k]; },
};

const context = {
  document, window: { location: { origin: "http://r-triy:8420" } },
  localStorage,
  console, setTimeout, fetch: async () => { throw new Error("no network in tests"); },
  URL: { createObjectURL: () => "", revokeObjectURL() {} },
  Set, Object, Math, Number, JSON, Error, String, Array, parseFloat, isNaN,
};
vm.createContext(context);
vm.runInContext(fs.readFileSync(path.join(__dirname, "static", "app.js"), "utf8"), context);

// A second script in the SAME context can see app.js's top-level `const`
// bindings (buildDynamicPanel, dynamicState, ...), which aren't global
// properties and so aren't reachable any other way.
function run(source) { return vm.runInContext(source, context); }

// Objects built inside the vm carry the CONTEXT's prototypes, so deepStrictEqual
// would reject them on identity alone. Round-tripping through JSON gives a plain
// host-realm value to compare - and payloads are JSON-bound anyway.
function json(source) { return JSON.parse(JSON.stringify(run(source))); }

// ---------- 1. the native panel set matches the shipped formats ----------
check(run(`[...NATIVE_PANELS].sort().join(",")`) ===
      "benco_receipt,benco_todo,c_maximus,digikey_bom,mouser_bom,plain,r_triy,r_triy_memo,receipt,todo",
      "NATIVE_PANELS covers this repo's formats plus the private BENCO ones that share their panels");
check(run(`JSON.stringify(PANEL_ALIASES)`) === '{"benco_receipt":"receipt","benco_todo":"todo"}',
      "the BENCO receipt/to-do reuse the generic panels rather than needing their own");

// ---------- 2. text / money fields (mirrors the Python fixture) ----------
run(`buildDynamicPanel({ type: "shop_note", fields: [
  { name: "title", kind: "line", default: "NOTE" },
  { name: "text", kind: "multiline", required: true },
  { name: "tax", kind: "money" },
]})`);
run(`dynamicState.inputs.title.value = "  Shop  ";
     dynamicState.inputs.text.value = " sweep the bay \\n";
     dynamicState.inputs.tax.value = "1.25";`);
assert.deepStrictEqual(json(`buildDynamicPayload("shop_note")`),
  { type: "shop_note", title: "Shop", text: "sweep the bay", tax: 1.25 });
check(true, "a generated panel builds a clean payload: stripped text, numeric money");

run(`dynamicState.inputs.title.value = ""; dynamicState.inputs.tax.value = "";
     dynamicState.inputs.text.value = "x";`);
assert.deepStrictEqual(json(`buildDynamicPayload("shop_note")`), { type: "shop_note", text: "x" });
check(true, "empty optional fields are omitted entirely, so template defaults still apply");

run(`dynamicState.inputs.text.value = "   ";`);
check(run(`(() => { try { buildDynamicPayload("shop_note"); return ""; }
                    catch (e) { return e.message; } })()`).includes("cannot be empty"),
      "a blank required field raises before anything is sent");

run(`dynamicState.inputs.text.value = "x"; dynamicState.inputs.tax.value = "lots";`);
check(run(`(() => { try { buildDynamicPayload("shop_note"); return ""; }
                    catch (e) { return e.message; } })()`).includes("not a valid number"),
      "a non-numeric money field raises with the value quoted");

// ---------- 3. item tables (mirrors the Python fixture) ----------
const BOM_FIELD = `{ name: "items", label: "line items", kind: "items", required: true, columns: [
  { name: "mfr_number", label: "MFR #", kind: "text" },
  { name: "description", kind: "text" },
  { name: "qty", kind: "number" },
  { name: "price", kind: "money" },
]}`;
run(`buildDynamicPanel({ type: "parts", fields: [${BOM_FIELD}] });
     for (let i = 0; i < 3; i++) addDynamicItemRow("items");
     const rows = dynamicState.itemRows.items.rows;
     const set = (r, o) => { for (const k of Object.keys(o)) r.inputs[k].value = o[k]; };
     set(rows[0], { mfr_number: " A1 ", description: " res ", qty: "10", price: "0.015" });
     set(rows[1], { mfr_number: "", description: "", qty: "1", price: "1" });
     set(rows[2], { mfr_number: "B2", description: "", qty: "0", price: "5" });`);
assert.deepStrictEqual(json(`buildDynamicPayload("parts").items`),
  [{ mfr_number: "A1", description: "res", qty: 10, price: 0.015 }]);
check(true, "generated item rows: blanks skipped, qty<=0 dropped, sub-cent price preserved exactly");

run(`const r = dynamicState.itemRows.items.rows;
     r[1].inputs.mfr_number.value = "a1"; r[1].inputs.qty.value = "1"; r[1].inputs.price.value = "1";`);
check(run(`(() => { try { buildDynamicPayload("parts"); return ""; }
                    catch (e) { return e.message; } })()`).toLowerCase().includes("duplicate"),
      "duplicate item identities are caught client-side, case-insensitively");

run(`buildDynamicPanel({ type: "parts", fields: [${BOM_FIELD}] });`);
check(run(`(() => { try { buildDynamicPayload("parts"); return ""; }
                    catch (e) { return e.message; } })()`).includes("at least one"),
      "a required-but-empty item list raises a clear error");

// ---------- 4. to-do rows ----------
run(`buildDynamicPanel({ type: "list", fields: [{ name: "items", kind: "todo_items", required: true }] });
     addDynamicTodoRow("items", "", false);
     addDynamicTodoRow("items", "", true);
     addDynamicTodoRow("items", "", true);
     addDynamicTodoRow("items", "", false);
     const t = dynamicState.todoRows.items.rows;
     t[0].taskIn.value = "sweep";
     t[1].taskIn.value = "SHOP"; t[1].numberedCb.checked = true;
     t[2].taskIn.value = "  ";
     t[3].taskIn.value = " mop ";`);
assert.deepStrictEqual(json(`buildDynamicPayload("list").items`),
  ["sweep", { text: "SHOP", header: true, numbered: true, checkbox: false, checklist: false }, "mop"]);
check(true, "generated to-do rows keep the task/header shape the server expects, dropping blanks");

// ---------- 5. live totals mirror the formatter's rounding ----------
run(`buildDynamicPanel({ type: "bom", fields: [
       { name: "shipping", kind: "money" },
       { name: "tax", kind: "money" },
       Object.assign(${BOM_FIELD}, { totals: "bom", columns: [
         { name: "mfr_number", label: "MFR #", kind: "text" },
         { name: "qty", kind: "number" },
         { name: "price", kind: "money" },
         { name: "tariff", kind: "money" },
       ]}),
     ]});
     addDynamicItemRow("items");
     const br = dynamicState.itemRows.items.rows[0];
     br.inputs.mfr_number.value = "X"; br.inputs.qty.value = "4";
     br.inputs.price.value = "2.15"; br.inputs.tariff.value = "0.817";
     dynamicState.inputs.shipping.value = "7.99";
     recalcDynamicTotals();`);
check(run(`dynamicState.itemRows.items.rows[0].totalEl.textContent`) === "$11.868",
      "a generated row's line total carries 3-decimal tariff precision, like the printed receipt");
// merch 8.60 + tariff 3.268 + shipping 7.99 = 19.858 -> rounds UP to 19.86
check(run(`dynamicState.itemRows.items.totalEl.textContent`) === "ORDER TOTAL: $19.86",
      "the generated order total rounds UP once at the end, matching the formatter");

// ---------- 6. to-do section headers: box + mutually exclusive bullet style ----------
run(`buildDynamicPanel({ type: "list", fields: [{ name: "items", kind: "todo_items" }] });
     addDynamicTodoRow("items", "", true);
     addDynamicTodoRow("items", "", false);
     const h = dynamicState.todoRows.items.rows[0];
     h.taskIn.value = "SHOP FLOOR";
     h.checkboxCb.checked = true;
     h.checklistCb.checked = true;
     h.checklistCb.listeners.change();       // ticking checklist unticks numbered
     dynamicState.todoRows.items.rows[1].taskIn.value = "sweep the bay";`);
assert.deepStrictEqual(json(`buildDynamicPayload("list").items`),
  [{ text: "SHOP FLOOR", header: true, numbered: false, checkbox: true, checklist: true },
   "sweep the bay"]);
check(true, "a header can carry its own box AND set its tasks to checklist style");

run(`const h2 = dynamicState.todoRows.items.rows[0];
     h2.numberedCb.checked = true;
     h2.numberedCb.listeners.change();       // ticking numbered unticks checklist`);
check(run(`dynamicState.todoRows.items.rows[0].checklistCb.checked`) === false,
      "numbered and checklist are mutually exclusive - ticking one unticks the other");

// ---------- 7. remembered field defaults, scoped (the same rules as printer_logic) ----------
check(run(`rememberedDefault(SCOPE_RECEIPT, "closing")`) === null,
      "with nothing stored, there is no remembered default");
check(run(`fieldDefaultValue(SCOPE_RECEIPT, { name: "closing", default: "the floor is clear." })`) === "the floor is clear.",
      "a field with no remembered default takes its template default");

run(`rememberDefault(SCOPE_RECEIPT, "closing", "  Have a nice day!  ")`);
check(run(`rememberedDefault(SCOPE_RECEIPT, "closing")`) === "Have a nice day!",
      "a set default is remembered, stripped of surrounding whitespace");
check(run(`fieldDefaultValue(SCOPE_RECEIPT, { name: "closing", default: "the floor is clear." })`) === "Have a nice day!",
      "a remembered default overrides the template's own default");

// TWO SEPARATE TAGLINES: the to-do scope is independent of the receipt scope.
run(`rememberDefault(SCOPE_TODO, "closing", "the floor will be clear.")`);
check(run(`rememberedDefault(SCOPE_TODO, "closing")`) === "the floor will be clear.",
      "the to-do tagline is remembered separately");
check(run(`rememberedDefault(SCOPE_RECEIPT, "closing")`) === "Have a nice day!",
      "setting the to-do tagline does not disturb the receipt one");
check(run(`fieldDefaultValue(SCOPE_RECEIPT, { name: "title", default: "HOLDINGS" })`) === "HOLDINGS",
      "a remembered default for one field doesn't leak into another");

run(`rememberDefault(SCOPE_RECEIPT, "closing", "   ")`);
check(run(`rememberedDefault(SCOPE_RECEIPT, "closing")`) === null,
      "an empty value clears that scope's remembered default");
check(run(`rememberedDefault(SCOPE_TODO, "closing")`) === "the floor will be clear.",
      "clearing the receipt scope leaves the to-do scope intact");

// The desktop (printer_logic) and the browser (app.js) must agree on the shape,
// since the two are hand-mirrored. Reset, store two, and confirm the JSON is
// exactly what printer_logic writes: {field_defaults: {scope: {name: value}}}.
run(`localStorage.removeItem(PREFS_KEY);
     rememberDefault(SCOPE_RECEIPT, "closing", "the floor is clear.");
     rememberDefault(SCOPE_TODO, "closing", "the floor will be clear.")`);
assert.deepStrictEqual(JSON.parse(_store["bencprint:prefs"]), {
  field_defaults: {
    receipt: { closing: "the floor is clear." },
    todo: { closing: "the floor will be clear." },
  },
});
check(true, "the persisted prefs JSON matches the nested scope shape printer_logic uses");

console.log("\n" + (failures === 0 ? "ALL APP.JS TESTS PASSED" : failures + " TEST(S) FAILED"));
process.exit(failures === 0 ? 0 : 1);
