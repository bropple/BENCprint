"use strict";
/* Browser counterpart to gui/printer_gui.py. Mirrors the desktop app's
   behavior: three toggled panels, live-computed totals, text retained after a
   send (with a manual Clear field button), and Excel import/export. The payload
   shapes match gui/printer_logic.py's build_payload exactly - formatter.py on
   the server validates either way. */

/* Formats are drop-in files on the server (server/formats/), so the format list
   is whatever GET /formats reports - the <select> is rendered server-side from
   it, and its option VALUES are message types (not display labels). These eight
   have hand-built panels below; any other format gets one generated from the
   fields its manifest declares. */
const NATIVE_PANELS = new Set([
  "plain", "receipt", "todo", "mouser_bom", "digikey_bom",
  // Private (BENCprint-BENCO-Templates). Listed because they share a schema
  // with the generic ones and reuse the same panels when installed; they're
  // simply never offered when they aren't, since the picker only shows what
  // the server actually has.
  "r_triy", "r_triy_memo", "c_maximus", "benco_receipt", "benco_todo",
]);

// ---------- remembered field defaults (mirror of printer_logic's prefs) ----------
// A user can remember their own default for a field, keyed by (SCOPE, name), so
// e.g. a preferred closing line ("tagline") pre-fills on every visit. The scope
// keeps groups independent - the receipt and both BOM panels share SCOPE_RECEIPT
// (one tagline), the to-do list uses SCOPE_TODO (its own), and a generated
// format uses its own type - so the taglines can be remembered separately.
// Kept in localStorage in the SAME shape the desktop app persists to its prefs
// file: {"field_defaults": {scope: {name: value}}}. Server/templates untouched.
const PREFS_KEY = "bencprint:prefs";
const SCOPE_RECEIPT = "receipt";   // receipt + both BOM panels (mirror of printer_logic)
const SCOPE_TODO = "todo";

function loadPrefs() {
  try { return JSON.parse(localStorage.getItem(PREFS_KEY)) || {}; }
  catch { return {}; }
}
function fieldDefaults() {
  const d = loadPrefs().field_defaults;
  return (d && typeof d === "object") ? d : {};
}
function rememberedDefault(scope, name) {
  const scoped = fieldDefaults()[scope];
  const v = scoped && scoped[name];
  return (typeof v === "string" && v !== "") ? v : null;
}
function rememberDefault(scope, name, value) {
  const prefs = loadPrefs();
  prefs.field_defaults = fieldDefaults();
  const scoped = (prefs.field_defaults[scope] && typeof prefs.field_defaults[scope] === "object")
    ? prefs.field_defaults[scope] : {};
  prefs.field_defaults[scope] = scoped;
  value = (value || "").trim();
  if (value) scoped[name] = value;
  else {
    delete scoped[name];
    if (!Object.keys(scoped).length) delete prefs.field_defaults[scope];
  }
  try { localStorage.setItem(PREFS_KEY, JSON.stringify(prefs)); } catch { /* ignore */ }
}
// The value to pre-fill a declared field with: the remembered default (in this
// scope) if set, else the template's declared default. Mirrors field_default.
function fieldDefaultValue(scope, field) {
  const remembered = rememberedDefault(scope, field.name);
  if (remembered != null) return remembered;
  return field.default == null ? "" : String(field.default);
}
// Wire a "★" button so it remembers `input`'s current value as the default for
// (scope, fieldName); empty clears it. Shared by hand-built and generated panels.
function wireDefaultStar(btn, input, scope, fieldName) {
  btn.textContent = "★";
  btn.title = "remember this as the default " + fieldName;
  btn.addEventListener("click", () => {
    const value = input.value.trim();
    rememberDefault(scope, fieldName, value);
    setStatus(value ? `remembered "${value}" as the default ${fieldName}.`
                    : `cleared the default ${fieldName}.`);
  });
}

// BENCO variant -> the hand-built panel it shares. Mirrors PANEL_ALIASES in
// gui/printer_logic.py.
const PANEL_ALIASES = { benco_receipt: "receipt", benco_todo: "todo" };

const formatsByType = {};   // type -> manifest, filled by loadFormats()

const $ = (id) => document.getElementById(id);

// ---------- money helpers (mirror formatter.py / printer_gui.py) ----------
const round2 = (v) => Math.round(v * 100) / 100;
const round3 = (v) => Math.round(v * 1000) / 1000;

function fmtMoney(v) {
  return "$" + v.toFixed(2);
}

// Up to 3 decimals, trailing zeros trimmed, minimum 2 - matches
// MouserItemRow.update_total's display of the tariff-inclusive line total.
function fmtPrecise3(v) {
  let s = v.toFixed(3).replace(/0+$/, "").replace(/\.$/, "");
  if (!s.includes(".")) s += ".00";
  else if (s.split(".")[1].length < 2) s += "0";
  return "$" + s;
}

// Grand total: merch to cents + tariff to 3 decimals + shipping + tax, rounded
// UP to a payable cent (with the float-noise guard). Mirrors _round_up_to_cent +
// recalc_mouser_total.
function mouserOrderTotal(merch, tariff, shipping, tax) {
  const raw = round2(merch) + round3(tariff) + shipping + tax;
  return Math.ceil(Number((raw * 100).toFixed(6))) / 100;
}

const parseNum = (s) => {
  const v = parseFloat((s || "").trim());
  return Number.isNaN(v) ? null : v;
};

// ---------- state ----------
const bencoRows = [];
const mouserRows = [];
const digikeyRows = [];  // DigiKey BOM: intentional mirror of the Mouser rows
const todoRows = [];     // BENCO To-Do: one task string per row
let pendingUpload = null; // {mode, onDone} while the shared file dialog is open

// ---------- panel toggling (mirror _on_type_change) ----------
function onTypeChange() {
  const t = $("type").value;
  for (const id of ["subject-panel", "text-panel", "receipt-panel", "mouser-panel",
                    "digikey-panel", "todo-panel", "dynamic-panel"]) {
    $(id).classList.add("hidden");
  }
  if (!NATIVE_PANELS.has(t)) {
    buildDynamicPanel(formatsByType[t]);
    $("dynamic-panel").classList.remove("hidden");
    return;
  }
  const panel = PANEL_ALIASES[t] || t;
  if (panel === "receipt") {
    $("receipt-panel").classList.remove("hidden");
  } else if (panel === "mouser_bom") {
    $("mouser-panel").classList.remove("hidden");
  } else if (panel === "digikey_bom") {
    $("digikey-panel").classList.remove("hidden");
  } else if (panel === "todo") {
    $("todo-panel").classList.remove("hidden");
  } else {
    if (panel === "r_triy_memo") $("subject-panel").classList.remove("hidden");
    $("text-panel").classList.remove("hidden");
  }
}

// ---------- format discovery ----------
async function loadFormats(announce = false) {
  let data;
  try {
    const resp = await fetch("/formats");
    if (!resp.ok) throw new Error(resp.statusText);
    data = await resp.json();
  } catch (e) {
    if (announce) setStatus("could not read the format list: " + e.message, true);
    return;
  }

  for (const key of Object.keys(formatsByType)) delete formatsByType[key];
  for (const fmt of data.formats || []) formatsByType[fmt.type] = fmt;

  // Rebuild the picker, keeping the current selection if it still exists.
  const sel = $("type");
  const previous = sel.value;
  sel.innerHTML = "";
  for (const fmt of data.formats || []) {
    const opt = document.createElement("option");
    opt.value = fmt.type;
    opt.textContent = fmt.label || fmt.type;
    if (fmt.description) opt.title = fmt.description;
    sel.append(opt);
  }
  sel.value = formatsByType[previous] ? previous : (sel.options[0] ? sel.options[0].value : previous);
  onTypeChange();

  // A template that failed to load says why, rather than just not appearing.
  if (data.errors && data.errors.length) {
    setStatus(`${data.errors.length} template(s) failed to load: ` +
              data.errors.map((e) => `${e.file} (${e.error})`).join("; "), true);
  } else if (announce) {
    setStatus(`${(data.formats || []).length} formats available.`);
  }
}

// ---------- generated panels (any format without a hand-built one) ----------
const dynamicState = { fields: [], inputs: {}, itemRows: {}, todoRows: {}, scope: "" };

function buildDynamicPanel(fmt) {
  const host = $("dynamic-panel");
  host.innerHTML = "";
  dynamicState.fields = (fmt && fmt.fields) || [];
  dynamicState.inputs = {};
  dynamicState.itemRows = {};
  dynamicState.todoRows = {};
  // A generated format remembers its fields under its own type, independent of
  // the other formats' remembered defaults.
  dynamicState.scope = (fmt && fmt.type) || "";
  if (!fmt) return;

  if (fmt.description) {
    const p = document.createElement("p");
    p.className = "dim-label";
    p.textContent = fmt.description;
    host.append(p);
  }
  if (!dynamicState.fields.length) {
    const p = document.createElement("p");
    p.className = "dim-label";
    p.textContent = "This format declares no input fields - it prints as-is.";
    host.append(p);
  }

  for (const field of dynamicState.fields) {
    const kind = field.kind || "line";
    if (kind === "multiline") host.append(dynField(field, mkTextarea(field)));
    else if (kind === "items") host.append(dynItemsField(field));
    else if (kind === "todo_items") host.append(dynTodoField(field));
    else if (kind === "choice") host.append(dynField(field, mkSelect(field), true));
    else host.append(dynLineField(field));   // line / money / number
  }
}

// A line-type field: label + input, and for a plain `line` a ★ that remembers
// its current value as the default (same mechanism as the hand-built closing).
function dynLineField(field) {
  const input = mkFieldInput(field);
  const wrap = dynField(field, input, true);
  if ((field.kind || "line") === "line") {
    const star = document.createElement("button");
    star.className = "minor-btn star-btn";
    star.type = "button";
    wireDefaultStar(star, input, dynamicState.scope, field.name);
    wrap.append(star);
  }
  return wrap;
}

function dynLabelText(field) {
  return (field.label || field.name) + (field.required ? " *" : "") + ":";
}

function dynField(field, control, inline) {
  const wrap = document.createElement("div");
  wrap.className = inline ? "field-row" : "";
  const label = document.createElement("label");
  label.className = inline ? "" : "dim-label";
  label.textContent = dynLabelText(field);
  wrap.append(label, control);
  return wrap;
}

function mkFieldInput(field) {
  const i = document.createElement("input");
  i.type = "text";
  i.className = (field.kind === "money" || field.kind === "number") ? "narrow" : "grow";
  // A remembered default (e.g. a saved tagline) pre-fills over the template's.
  i.value = fieldDefaultValue(dynamicState.scope, field);
  if (field.kind === "money" || field.kind === "number") {
    i.addEventListener("input", recalcDynamicTotals);
  }
  dynamicState.inputs[field.name] = i;
  return i;
}

function mkTextarea(field) {
  const t = document.createElement("textarea");
  t.rows = 10;
  t.value = field.default == null ? "" : String(field.default);
  dynamicState.inputs[field.name] = t;
  return t;
}

function mkSelect(field) {
  const s = document.createElement("select");
  for (const option of field.options || []) {
    const o = document.createElement("option");
    o.value = o.textContent = option;
    s.append(o);
  }
  if (field.default) s.value = String(field.default);
  dynamicState.inputs[field.name] = s;
  return s;
}

function dynItemsField(field) {
  const wrap = document.createElement("div");
  const columns = field.columns || [];
  // A wide text column (a description) gets its own line under the row, the
  // same shape the Mouser panel uses - they run far too long to share a line.
  const wideCol = columns.find((c) => (c.kind || "text") === "text" && (c.width || 12) >= 24) || null;
  const inlineCols = columns.filter((c) => c !== wideCol);

  const label = document.createElement("label");
  label.className = "dim-label";
  label.textContent = dynLabelText(field);
  wrap.append(label);

  const header = document.createElement("div");
  header.className = "item-header";
  for (const col of inlineCols) {
    const span = document.createElement("span");
    span.textContent = col.label || col.name;
    span.style.width = Math.min(col.width || 12, 18) + "ch";
    header.append(span);
  }
  wrap.append(header);

  const rowsEl = document.createElement("div");
  rowsEl.className = "rows";
  wrap.append(rowsEl);

  const rows = [];
  dynamicState.itemRows[field.name] = { rows, field, rowsEl, inlineCols, wideCol };

  const btnRow = document.createElement("div");
  btnRow.className = "btn-row";
  const add = document.createElement("button");
  add.className = "minor-btn";
  add.textContent = "+ Add Item";
  add.addEventListener("click", () => addDynamicItemRow(field.name));
  btnRow.append(add);
  wrap.append(btnRow);

  if (field.totals) {
    const totalRow = document.createElement("div");
    totalRow.className = "total-row";
    const span = document.createElement("span");
    span.className = "total";
    span.textContent = "TOTAL: $0.00";
    dynamicState.itemRows[field.name].totalEl = span;
    totalRow.append(span);
    wrap.append(totalRow);
  }

  setTimeout(() => addDynamicItemRow(field.name), 0);
  return wrap;
}

function addDynamicItemRow(fieldName) {
  const state = dynamicState.itemRows[fieldName];
  if (!state) return;
  const row = { inputs: {} };
  const el = document.createElement("div");
  el.className = "item-row";
  const line = document.createElement("div");
  line.className = "item-line";

  for (const col of state.inlineCols) {
    const input = mkInput(col.name, "");
    input.style.width = Math.min(col.width || 12, 18) + "ch";
    input.placeholder = col.label || col.name;
    input.addEventListener("input", recalcDynamicTotals);
    row.inputs[col.name] = input;
    line.append(input);
  }

  const total = document.createElement("span");
  total.className = "mtotal";
  if (state.field.totals) line.append(total);
  row.totalEl = total;

  const rm = mkRemove(() => {
    el.remove();
    state.rows.splice(state.rows.indexOf(row), 1);
    recalcDynamicTotals();
  });
  line.append(...mkMove(state.rowsEl, state.rows, row), rm);
  el.append(line);

  if (state.wideCol) {
    const wide = mkInput(state.wideCol.name, "");
    wide.placeholder = state.wideCol.label || state.wideCol.name;
    row.inputs[state.wideCol.name] = wide;
    el.append(wide);
  }

  state.rowsEl.append(el);
  row.el = el;
  state.rows.push(row);
  recalcDynamicTotals();
}

function dynTodoField(field) {
  const wrap = document.createElement("div");
  const label = document.createElement("label");
  label.className = "dim-label";
  label.textContent = dynLabelText(field);
  wrap.append(label);

  const rowsEl = document.createElement("div");
  rowsEl.className = "rows";
  wrap.append(rowsEl);

  const rows = [];
  dynamicState.todoRows[field.name] = { rows, rowsEl };

  const btnRow = document.createElement("div");
  btnRow.className = "btn-row";
  for (const [text, isHeader] of [["+ Add Item", false], ["+ Add Header", true]]) {
    const b = document.createElement("button");
    b.className = "minor-btn";
    b.textContent = text;
    b.addEventListener("click", () => addDynamicTodoRow(field.name, "", isHeader));
    btnRow.append(b);
  }
  wrap.append(btnRow);

  setTimeout(() => addDynamicTodoRow(field.name, "", false), 0);
  return wrap;
}

function addDynamicTodoRow(fieldName, text, isHeader) {
  const state = dynamicState.todoRows[fieldName];
  if (!state) return;
  const row = { isHeader };
  const el = document.createElement("div");
  el.className = "todo-row";
  const line = document.createElement("div");
  line.className = "todo-line";

  const bullet = document.createElement("span");
  bullet.className = "bullet";
  bullet.textContent = isHeader ? "H" : "-";
  const taskIn = mkInput("task", text);
  taskIn.placeholder = isHeader ? "section header" : "a task to do";
  const extras = [];
  if (isHeader) {
    taskIn.classList.add("header-input");
    extras.push(...mkTodoHeaderToggles(row, {}));
  }
  const rm = mkRemove(() => {
    el.remove();
    state.rows.splice(state.rows.indexOf(row), 1);
  });
  line.append(bullet, taskIn, ...extras, ...mkMove(state.rowsEl, state.rows, row), rm);
  el.append(line);
  state.rowsEl.append(el);
  Object.assign(row, { el, taskIn });
  state.rows.push(row);
}

// Live totals for a generated table, driven by the field's `totals` mode. Same
// rule as the hand-built panels: merchandise to cents, tariff to 3 decimals,
// one round-UP at the very end.
function recalcDynamicTotals() {
  for (const state of Object.values(dynamicState.itemRows)) {
    if (!state.field.totals) continue;
    let merch = 0, tariff = 0;
    for (const row of state.rows) {
      const qty = parseNum(row.inputs.qty ? row.inputs.qty.value : "0") || 0;
      const price = parseNum(row.inputs.price ? row.inputs.price.value : "0") || 0;
      const t = parseNum(row.inputs.tariff ? row.inputs.tariff.value : "0") || 0;
      merch += qty * price;
      tariff += qty * t;
      if (row.totalEl) row.totalEl.textContent = fmtPrecise3(qty * (price + t));
    }
    const extras = dynNumber("shipping") + dynNumber("tax");
    const raw = state.field.totals === "bom"
      ? round2(merch) + round3(tariff) + extras
      : round2(merch) + extras;
    const label = state.field.totals === "bom" ? "ORDER TOTAL" : "TOTAL";
    if (state.totalEl) {
      state.totalEl.textContent = label + ": " + fmtMoney(Math.ceil(Number((raw * 100).toFixed(6))) / 100);
    }
  }
}

function dynNumber(name) {
  const input = dynamicState.inputs[name];
  return input ? (parseNum(input.value) || 0) : 0;
}

// Mirror of printer_logic.build_dynamic_payload - the two clients must agree on
// what a declared field turns into, since neither one is the server's schema.
function buildDynamicPayload(type) {
  const payload = { type };
  for (const field of dynamicState.fields) {
    const kind = field.kind || "line";
    const label = field.label || field.name;

    if (kind === "items") {
      const items = cleanDynamicItems(field);
      if (!items.length) {
        if (field.required) throw new Error(`add at least one ${label.replace(/s$/, "")}`);
        continue;
      }
      payload[field.name] = items;
      continue;
    }
    if (kind === "todo_items") {
      const items = cleanDynamicTodo(field);
      if (!items.length) {
        if (field.required) throw new Error(`add at least one ${label.replace(/s$/, "")}`);
        continue;
      }
      payload[field.name] = items;
      continue;
    }

    const input = dynamicState.inputs[field.name];
    const raw = input ? input.value.trim() : "";
    if (!raw) {
      if (field.required) throw new Error(`${label} cannot be empty`);
      continue;
    }
    if (kind === "money" || kind === "number") {
      const value = parseNum(raw);
      if (value === null) throw new Error(`${label} "${raw}" is not a valid number`);
      payload[field.name] = value;
    } else {
      payload[field.name] = raw;
    }
  }
  return payload;
}

function cleanDynamicItems(field) {
  const state = dynamicState.itemRows[field.name];
  if (!state) return [];
  const columns = field.columns || [];
  if (!columns.length) return [];
  const keyCol = columns[0].name;
  const clean = [];
  for (const row of state.rows) {
    const key = (row.inputs[keyCol] ? row.inputs[keyCol].value : "").trim();
    if (!key) continue;
    const item = { [keyCol]: key };
    for (const col of columns.slice(1)) {
      const raw = (row.inputs[col.name] ? row.inputs[col.name].value : "").trim();
      if (col.kind === "number" || col.kind === "money") {
        if (raw === "") { item[col.name] = 0; continue; }
        const value = parseNum(raw);
        if (value === null) throw new Error(`item "${key}" has a non-numeric ${col.label || col.name}`);
        item[col.name] = value;
      } else {
        item[col.name] = raw;
      }
    }
    if ("qty" in item && item.qty <= 0) continue;
    clean.push(item);
  }
  assertNoDupes(clean.map((i) => i[keyCol]), columns[0].label || keyCol);
  return clean;
}

function cleanDynamicTodo(field) {
  const state = dynamicState.todoRows[field.name];
  if (!state) return [];
  const items = [];
  for (const row of state.rows) {
    const text = row.taskIn.value.trim();
    if (!text) continue;
    if (row.isHeader) items.push(todoHeaderItem(row, text));
    else items.push(text);
  }
  return items;
}

// ---------- BENCO Receipt item rows (mirror ItemRow) ----------
function addBencoRow(name = "", qty = 1, price = 0) {
  const row = { name, qty, price };
  const el = document.createElement("div");
  el.className = "item-row";

  const line = document.createElement("div");
  line.className = "item-line";

  const nameIn = mkInput("name", name);
  const qtyIn = mkInput("qty", qty === "" ? "" : String(qty));
  const priceIn = mkInput("price", price === "" ? "" : trimPrice(price));
  const sub = document.createElement("span");
  sub.className = "subtotal";
  const rm = mkRemove(() => removeBencoRow(row));

  line.append(nameIn, qtyIn, priceIn, sub, ...mkMove($("benco-rows"), bencoRows, row), rm);
  el.append(line);
  $("benco-rows").append(el);

  Object.assign(row, { el, nameIn, qtyIn, priceIn, sub });
  const update = () => { updateBencoSubtotal(row); recalcBencoTotal(); };
  for (const inp of [nameIn, qtyIn, priceIn]) inp.addEventListener("input", update);
  bencoRows.push(row);
  updateBencoSubtotal(row);
  recalcBencoTotal();
}

function updateBencoSubtotal(row) {
  const q = parseNum(row.qtyIn.value), p = parseNum(row.priceIn.value);
  row.sub.textContent = (q === null || p === null) ? "--" : fmtMoney(q * p);
}

function removeBencoRow(row) {
  row.el.remove();
  bencoRows.splice(bencoRows.indexOf(row), 1);
  recalcBencoTotal();
}

function recalcBencoTotal() {
  let subtotal = 0;
  for (const r of bencoRows) {
    const q = parseNum(r.qtyIn.value), p = parseNum(r.priceIn.value);
    if (q !== null && p !== null) subtotal += q * p;
  }
  const tax = parseNum($("benco-tax").value) || 0;
  // Mirror the formatter: round the subtotal to a cent, add tax, round UP.
  const total = Math.ceil(Number(((round2(subtotal) + tax) * 100).toFixed(6))) / 100;
  $("benco-total").textContent = "TOTAL: " + fmtMoney(total);
}

// ---------- Mouser BOM item rows (mirror MouserItemRow) ----------
function addMouserRow(mfr = "", desc = "", qty = 1, price = 0, tariff = 0) {
  const row = {};
  const el = document.createElement("div");
  el.className = "item-row";

  const line = document.createElement("div");
  line.className = "item-line";
  const mfrIn = mkInput("mfr", mfr);
  const qtyIn = mkInput("mqty", qty === "" ? "" : String(qty));
  const priceIn = mkInput("mprice", price === "" ? "" : trimPrice(price));
  const tariffIn = mkInput("tariff", tariff === "" ? "" : trimPrice(tariff));
  const total = document.createElement("span");
  total.className = "mtotal";
  const rm = mkRemove(() => removeMouserRow(row));
  line.append(mfrIn, qtyIn, priceIn, tariffIn, total, ...mkMove($("mouser-rows"), mouserRows, row), rm);

  const descIn = mkInput("desc", desc);
  descIn.placeholder = "description";

  el.append(line, descIn);
  $("mouser-rows").append(el);

  Object.assign(row, { el, mfrIn, descIn, qtyIn, priceIn, tariffIn, total });
  const update = () => { updateMouserTotal(row); recalcMouserTotal(); };
  for (const inp of [mfrIn, qtyIn, priceIn, tariffIn]) inp.addEventListener("input", update);
  mouserRows.push(row);
  updateMouserTotal(row);
  recalcMouserTotal();
}

function updateMouserTotal(row) {
  const q = parseNum(row.qtyIn.value), p = parseNum(row.priceIn.value);
  const tRaw = row.tariffIn.value.trim();
  const t = tRaw === "" ? 0 : parseNum(tRaw);
  row.total.textContent = (q === null || p === null || t === null) ? "--" : fmtPrecise3(q * (p + t));
}

function removeMouserRow(row) {
  row.el.remove();
  mouserRows.splice(mouserRows.indexOf(row), 1);
  recalcMouserTotal();
}

function recalcMouserTotal() {
  let merch = 0, tariff = 0;
  for (const r of mouserRows) {
    const q = parseNum(r.qtyIn.value), p = parseNum(r.priceIn.value);
    const tRaw = r.tariffIn.value.trim();
    const t = tRaw === "" ? 0 : parseNum(tRaw);
    if (q === null || p === null || t === null) continue;
    merch += q * p;
    tariff += q * t;
  }
  const shipping = parseNum($("mouser-shipping").value) || 0;
  const tax = parseNum($("mouser-tax").value) || 0;
  $("mouser-total").textContent = "ORDER TOTAL: " + fmtMoney(mouserOrderTotal(merch, tariff, shipping, tax));
}

// ---------- DigiKey BOM item rows (intentional mirror of the Mouser rows;
// same schema, so it reuses the same row markup and math) ----------
function addDigikeyRow(mfr = "", desc = "", qty = 1, price = 0, tariff = 0) {
  const row = {};
  const el = document.createElement("div");
  el.className = "item-row";

  const line = document.createElement("div");
  line.className = "item-line";
  const mfrIn = mkInput("mfr", mfr);
  const qtyIn = mkInput("mqty", qty === "" ? "" : String(qty));
  const priceIn = mkInput("mprice", price === "" ? "" : trimPrice(price));
  const tariffIn = mkInput("tariff", tariff === "" ? "" : trimPrice(tariff));
  const total = document.createElement("span");
  total.className = "mtotal";
  const rm = mkRemove(() => removeDigikeyRow(row));
  line.append(mfrIn, qtyIn, priceIn, tariffIn, total, ...mkMove($("digikey-rows"), digikeyRows, row), rm);

  const descIn = mkInput("desc", desc);
  descIn.placeholder = "description";

  el.append(line, descIn);
  $("digikey-rows").append(el);

  Object.assign(row, { el, mfrIn, descIn, qtyIn, priceIn, tariffIn, total });
  const update = () => { updateDigikeyTotal(row); recalcDigikeyTotal(); };
  for (const inp of [mfrIn, qtyIn, priceIn, tariffIn]) inp.addEventListener("input", update);
  digikeyRows.push(row);
  updateDigikeyTotal(row);
  recalcDigikeyTotal();
}

function updateDigikeyTotal(row) {
  const q = parseNum(row.qtyIn.value), p = parseNum(row.priceIn.value);
  const tRaw = row.tariffIn.value.trim();
  const t = tRaw === "" ? 0 : parseNum(tRaw);
  row.total.textContent = (q === null || p === null || t === null) ? "--" : fmtPrecise3(q * (p + t));
}

function removeDigikeyRow(row) {
  row.el.remove();
  digikeyRows.splice(digikeyRows.indexOf(row), 1);
  recalcDigikeyTotal();
}

function recalcDigikeyTotal() {
  let merch = 0, tariff = 0;
  for (const r of digikeyRows) {
    const q = parseNum(r.qtyIn.value), p = parseNum(r.priceIn.value);
    const tRaw = r.tariffIn.value.trim();
    const t = tRaw === "" ? 0 : parseNum(tRaw);
    if (q === null || p === null || t === null) continue;
    merch += q * p;
    tariff += q * t;
  }
  const shipping = parseNum($("digikey-shipping").value) || 0;
  const tax = parseNum($("digikey-tax").value) || 0;
  $("digikey-total").textContent = "ORDER TOTAL: " + fmtMoney(mouserOrderTotal(merch, tariff, shipping, tax));
}

// ---------- BENCO To-Do rows (a task, or a section header) ----------
// A header carries three switches, mirroring TodoItemRow in the desktop app:
//   box       -> the header itself prints as "[ ] SECTION" (tasks then indent)
//   numbered  -> its tasks print "1. ", "2. " ...
//   checklist -> its tasks print "[ ] "
// box is independent; numbered and checklist are the same setting (the section's
// task bullet) spelled two ways, so ticking one unticks the other.
function addTodoRow(text = "", isHeader = false, numbered = false, checkbox = false, checklist = false) {
  const row = { isHeader };
  const el = document.createElement("div");
  el.className = "todo-row";
  const line = document.createElement("div");
  line.className = "todo-line";

  const bullet = document.createElement("span");
  bullet.className = "bullet";
  bullet.textContent = isHeader ? "H" : "-";
  const taskIn = mkInput("task", text);
  taskIn.placeholder = isHeader ? "section header" : "a task to do";
  const rm = mkRemove(() => removeTodoRow(row));

  const extras = [];
  if (isHeader) {
    taskIn.classList.add("header-input");
    extras.push(...mkTodoHeaderToggles(row, { numbered, checkbox, checklist }));
  }

  line.append(bullet, taskIn, ...extras, ...mkMove($("todo-rows"), todoRows, row), rm);
  el.append(line);
  $("todo-rows").append(el);

  Object.assign(row, { el, taskIn });
  todoRows.push(row);
}

// Shared by the hand-built to-do panel and any generated todo_items field, so
// the two can't drift apart on which switches a header offers.
function mkTodoHeaderToggles(row, state) {
  const mk = (name, checked) => {
    const label = document.createElement("label");
    label.className = "todo-numbered";
    const cb = document.createElement("input");
    cb.type = "checkbox";
    cb.checked = !!checked;
    label.append(cb, document.createTextNode(" " + name));
    return { label, cb };
  };
  const box = mk("box", state.checkbox);
  const numbered = mk("numbered", state.numbered);
  const checklist = mk("checklist", state.checklist);

  numbered.cb.addEventListener("change", () => { if (numbered.cb.checked) checklist.cb.checked = false; });
  checklist.cb.addEventListener("change", () => { if (checklist.cb.checked) numbered.cb.checked = false; });

  row.checkboxCb = box.cb;
  row.numberedCb = numbered.cb;
  row.checklistCb = checklist.cb;
  return [box.label, numbered.label, checklist.label];
}

// A header row -> the payload dict the server expects. One place, so the
// hand-built and generated to-do panels always agree.
function todoHeaderItem(row, text) {
  return {
    text, header: true,
    numbered: row.numberedCb.checked,
    checkbox: row.checkboxCb.checked,
    checklist: row.checklistCb.checked,
  };
}

function removeTodoRow(row) {
  row.el.remove();
  todoRows.splice(todoRows.indexOf(row), 1);
}

// A task row -> its text string; a header row -> {text, header, numbered,
// checkbox, checklist}.
function todoItems() {
  const items = [];
  for (const r of todoRows) {
    const text = r.taskIn.value.trim();
    if (!text) continue;
    if (r.isHeader) items.push(todoHeaderItem(r, text));
    else items.push(text);
  }
  if (!items.length) throw new Error("add at least one to-do item");
  return items;
}

// ---------- small DOM helpers ----------
function mkInput(cls, value) {
  const i = document.createElement("input");
  i.type = "text";
  i.className = cls;
  i.value = value == null ? "" : value;
  return i;
}
function mkRemove(onClick) {
  const b = document.createElement("button");
  b.className = "remove-btn";
  b.textContent = "x";
  b.title = "remove";
  b.addEventListener("click", onClick);
  return b;
}

// Up/down reorder buttons for a row: reposition `row` within its array + the
// DOM container, so an entry can be moved without retyping it. `container` is
// the rows element, `rows` the backing array, `row` the {el,...} object.
function mkMove(container, rows, row) {
  const mk = (label, delta) => {
    const b = document.createElement("button");
    b.className = "move-btn";
    b.textContent = label;
    b.title = delta < 0 ? "move up" : "move down";
    b.addEventListener("click", () => {
      const idx = rows.indexOf(row), ni = idx + delta;
      if (ni < 0 || ni >= rows.length) return;      // already at an edge
      rows.splice(idx, 1);
      rows.splice(ni, 0, row);
      for (const r of rows) container.append(r.el);  // re-append in new order
    });
    return b;
  };
  return [mk("▲", -1), mk("▼", 1)];
}
// Trim a price/tariff to at most 4 decimals with no trailing zeros, matching
// set_data's display (bulk components have sub-cent unit prices like $0.015).
function trimPrice(v) {
  if (typeof v !== "number") return String(v);
  let s = v.toFixed(4).replace(/0+$/, "").replace(/\.$/, "");
  return s === "" ? "0" : s;
}

// ---------- payload building (mirror build_payload + on_send) ----------
function bencoItems() {
  const clean = [];
  for (const r of bencoRows) {
    const name = r.nameIn.value.trim();
    if (!name) continue;
    const qty = parseNum(r.qtyIn.value), price = parseNum(r.priceIn.value);
    if (qty === null || price === null) throw new Error(`item "${name}" has a non-numeric qty or price`);
    if (qty <= 0) continue;
    clean.push({ name, qty, price });
  }
  assertNoDupes(clean.map((i) => i.name), "item name(s)");
  return clean;
}

// Shared by both BOM kinds (Mouser / DigiKey) - same item schema.
function bomItems(rows) {
  const clean = [];
  for (const r of rows) {
    const mfr = r.mfrIn.value.trim();
    if (!mfr) continue;
    const qty = parseNum(r.qtyIn.value), price = parseNum(r.priceIn.value);
    const tRaw = r.tariffIn.value.trim();
    const tariff = tRaw === "" ? 0 : parseNum(tRaw);
    if (qty === null || price === null || tariff === null) throw new Error(`item "${mfr}" has a non-numeric qty, price, or tariff`);
    if (qty <= 0) continue;
    clean.push({ mfr_number: mfr, description: r.descIn.value.trim(), qty, price, tariff });
  }
  assertNoDupes(clean.map((i) => i.mfr_number), "MFR#(s)");
  return clean;
}

function assertNoDupes(names, label) {
  const seen = new Set(), dupes = [];
  for (const n of names) {
    const key = n.toLowerCase();
    if (seen.has(key) && !dupes.includes(n)) dupes.push(n);
    seen.add(key);
  }
  if (dupes.length) throw new Error(`duplicate ${label}: ${dupes.map((d) => `"${d}"`).join(", ")} - combine or rename before sending`);
}

function buildPayload(type) {
  const payload = { type };

  // A format with no hand-built panel is built entirely from its manifest.
  if (!NATIVE_PANELS.has(type)) return buildDynamicPayload(type);
  const panel = PANEL_ALIASES[type] || type;

  if (panel === "receipt") {
    const items = bencoItems();
    const title = $("benco-title").value.trim();
    const text = $("benco-note").value.trim();
    const closing = $("benco-closing").value.trim();
    const tax = $("benco-tax").value.trim();
    if (!items.length && !text) throw new Error("add at least one item, or some message text");
    if (title) payload.title = title;
    if (text) payload.text = text;
    if (items.length) payload.items = items;
    if (closing) payload.closing = closing;
    if (tax) {
      const t = parseNum(tax);
      if (t === null) throw new Error(`tax "${tax}" is not a valid number`);
      payload.tax = t;
    }
    return payload;
  }

  // Mouser and DigiKey BOMs build identically - only the field-id prefix
  // (and rows array) differ - so one branch handles both.
  if (panel === "mouser_bom" || panel === "digikey_bom") {
    const p = panel === "digikey_bom" ? "digikey" : "mouser";
    const items = bomItems(p === "digikey" ? digikeyRows : mouserRows);
    if (!items.length) throw new Error("add at least one item");
    const title = $(p + "-title").value.trim();
    const shipping = $(p + "-shipping").value.trim();
    const carrier = $(p + "-carrier").value.trim();
    const closing = $(p + "-closing").value.trim();
    const tax = $(p + "-tax").value.trim();
    if (title) payload.title = title;
    if (shipping) {
      const s = parseNum(shipping);
      if (s === null) throw new Error(`shipping "${shipping}" is not a valid number`);
      payload.shipping = s;
    }
    if (carrier) payload.carrier = carrier;
    if (closing) payload.closing = closing;
    if (tax) {
      const t = parseNum(tax);
      if (t === null) throw new Error(`tax "${tax}" is not a valid number`);
      payload.tax = t;
    }
    payload.items = items;
    return payload;
  }

  if (panel === "todo") {
    payload.items = todoItems();  // list of task strings (throws if none)
    const title = $("todo-title").value.trim();
    if (title) payload.title = title;
    const closing = $("todo-closing").value.trim();
    if (closing) payload.closing = closing;
    return payload;
  }

  const text = $("text-box").value.trim();
  if (!text) throw new Error("message text cannot be empty");
  payload.text = text;
  if (panel === "r_triy_memo") {
    const subject = $("subject").value.trim();
    if (subject) payload.subject = subject;
  }
  return payload;
}

// ---------- send ----------
function setStatus(msg, isError = false) {
  const el = $("status");
  el.textContent = msg;
  el.classList.toggle("error", isError);
}

async function onSend() {
  let payload;
  try {
    payload = buildPayload($("type").value);
  } catch (e) {
    setStatus(e.message, true);
    return;
  }

  const btn = $("send");
  btn.disabled = true;
  setStatus("sending...");
  try {
    const resp = await fetch($("endpoint").value.trim(), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (resp.ok) {
      setStatus("printed.");
      // Text is deliberately RETAINED after a send (use Clear field to wipe it),
      // matching the desktop app.
    } else {
      let msg;
      try { msg = (await resp.json()).error || resp.statusText; }
      catch { msg = resp.statusText; }
      setStatus("failed: " + msg, true);
    }
  } catch (e) {
    setStatus("could not reach the printer endpoint: " + e.message, true);
  } finally {
    btn.disabled = false;
  }
}

// ---------- Excel import / export ----------
function chooseFile(mode, onDone) {
  pendingUpload = { mode, onDone };
  const input = $("file-input");
  input.value = "";
  input.click();
}

async function onFileChosen() {
  const input = $("file-input");
  const file = input.files[0];
  if (!file || !pendingUpload) return;
  const { mode, onDone } = pendingUpload;
  pendingUpload = null;
  await uploadFile(file, mode, onDone, false);
}

async function uploadFile(file, mode, onDone, force) {
  const fd = new FormData();
  fd.append("file", file);
  fd.append("mode", mode);
  if (force) fd.append("force", "true");
  setStatus("importing...");
  try {
    const resp = await fetch("/upload", { method: "POST", body: fd });
    if (resp.status === 409) {
      // Not recognizably a Mouser export - mirror the desktop's confirm dialog.
      if (confirm("This file doesn't have the columns a real Mouser order export has (Mouser #:, Mfr. #:, etc). Try importing it as a Mouser BOM anyway?")) {
        await uploadFile(file, mode, onDone, true);
      } else {
        setStatus("");
      }
      return;
    }
    const data = await resp.json();
    if (!resp.ok) { setStatus("import failed: " + (data.error || resp.statusText), true); return; }
    onDone(data);
  } catch (e) {
    setStatus("import failed: " + e.message, true);
  }
}

function importBenco() {
  chooseFile("receipt", (data) => {
    for (const r of [...bencoRows]) removeBencoRow(r);
    for (const it of data.items) addBencoRow(it.name, it.qty, it.price);
    if (!data.items.length) addBencoRow();
    const m = data.meta || {};
    if (m.title) $("benco-title").value = m.title;
    if (m.note) $("benco-note").value = m.note;
    if (m.closing) $("benco-closing").value = m.closing;
    if (m.tax != null && m.tax !== "") $("benco-tax").value = m.tax;
    recalcBencoTotal();
    reportImport(data);
  });
}

function importMouser() {
  chooseFile("mouser", (data) => {
    for (const r of [...mouserRows]) removeMouserRow(r);
    for (const it of data.items) addMouserRow(it.mfr_number, it.description, it.qty, it.price, it.tariff);
    if (!data.items.length) addMouserRow();
    const m = data.meta || {};
    if (m.title) $("mouser-title").value = m.title;
    if (m.shipping != null && m.shipping !== "") $("mouser-shipping").value = m.shipping;
    if (m.carrier) $("mouser-carrier").value = m.carrier;
    if (m.closing) $("mouser-closing").value = m.closing;
    if (m.tax != null && m.tax !== "") $("mouser-tax").value = m.tax;
    recalcMouserTotal();
    reportImport(data);
  });
}

function importDigikey() {
  chooseFile("digikey", (data) => {
    for (const r of [...digikeyRows]) removeDigikeyRow(r);
    for (const it of data.items) addDigikeyRow(it.mfr_number, it.description, it.qty, it.price, it.tariff);
    if (!data.items.length) addDigikeyRow();
    const m = data.meta || {};
    if (m.title) $("digikey-title").value = m.title;
    if (m.shipping != null && m.shipping !== "") $("digikey-shipping").value = m.shipping;
    if (m.carrier) $("digikey-carrier").value = m.carrier;
    if (m.closing) $("digikey-closing").value = m.closing;
    if (m.tax != null && m.tax !== "") $("digikey-tax").value = m.tax;
    recalcDigikeyTotal();
    reportImport(data);
  });
}

function importTodo() {
  chooseFile("todo", (data) => {
    for (const r of [...todoRows]) removeTodoRow(r);
    for (const it of data.items) {
      if (it && typeof it === "object") {
        addTodoRow(it.text || "", !!it.header, !!it.numbered, !!it.checkbox, !!it.checklist);
      }
      else addTodoRow(it);   // plain-string task
    }
    if (!data.items.length) addTodoRow();
    if (data.meta && data.meta.title) $("todo-title").value = data.meta.title;
    if (data.meta && data.meta.closing) $("todo-closing").value = data.meta.closing;
    reportImport(data);
  });
}

function reportImport(data) {
  if (data.warnings && data.warnings.length) {
    setStatus("imported with warnings:\n" + data.warnings.slice(0, 10).join("\n"), true);
  } else {
    setStatus(`imported ${data.items.length} items.`);
  }
}

async function exportExcel(mode, body) {
  const suggested = { receipt: "receipt.xlsx", mouser: "mouser_bom.xlsx", digikey: "digikey_bom.xlsx", todo: "todo.xlsx" }[mode] || mode + ".xlsx";
  // Prompt for the filename first (before the server round trip). window.prompt
  // is the one "save as name" dialog that works in every browser on every OS -
  // the native showSaveFilePicker is Chromium-only AND disabled over plain HTTP
  // on a non-localhost host, i.e. exactly this LAN setup, so it'd never fire.
  const chosen = window.prompt("Save export as:", suggested);
  if (chosen === null) { setStatus("export cancelled."); return; }  // user hit Cancel
  let name = chosen.trim() || suggested;
  if (!/\.xlsx$/i.test(name)) name += ".xlsx";

  setStatus("exporting...");
  try {
    const resp = await fetch("/export", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (!resp.ok) {
      let msg; try { msg = (await resp.json()).error; } catch { msg = resp.statusText; }
      setStatus("export failed: " + msg, true);
      return;
    }
    const blob = await resp.blob();
    triggerDownload(blob, name);
    setStatus("exported " + name + ".");
  } catch (e) {
    setStatus("export failed: " + e.message, true);
  }
}

function exportBenco() {
  exportExcel("receipt", {
    mode: "receipt",
    items: bencoRows.map((r) => ({ name: r.nameIn.value, qty: r.qtyIn.value, price: r.priceIn.value })),
    title: $("benco-title").value,
    note: $("benco-note").value.trim(),
    closing: $("benco-closing").value,
    tax: $("benco-tax").value.trim(),
  });
}

function exportMouser() {
  exportExcel("mouser", {
    mode: "mouser",
    items: mouserRows.map((r) => ({
      mfr_number: r.mfrIn.value, description: r.descIn.value,
      qty: r.qtyIn.value, price: r.priceIn.value, tariff: r.tariffIn.value,
    })),
    title: $("mouser-title").value,
    shipping: $("mouser-shipping").value.trim(),
    carrier: $("mouser-carrier").value,
    closing: $("mouser-closing").value,
    tax: $("mouser-tax").value.trim(),
  });
}

function exportDigikey() {
  exportExcel("digikey", {
    mode: "digikey",
    items: digikeyRows.map((r) => ({
      mfr_number: r.mfrIn.value, description: r.descIn.value,
      qty: r.qtyIn.value, price: r.priceIn.value, tariff: r.tariffIn.value,
    })),
    title: $("digikey-title").value,
    shipping: $("digikey-shipping").value.trim(),
    carrier: $("digikey-carrier").value,
    closing: $("digikey-closing").value,
    tax: $("digikey-tax").value.trim(),
  });
}

function exportTodo() {
  const items = [];
  for (const r of todoRows) {
    const text = r.taskIn.value.trim();
    if (!text) continue;
    if (r.isHeader) items.push(todoHeaderItem(r, text));
    else items.push(text);
  }
  exportExcel("todo", { mode: "todo", items, title: $("todo-title").value, closing: $("todo-closing").value.trim() });
}

function triggerDownload(blob, name) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  document.body.append(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

// ---------- init ----------
function init() {
  $("endpoint").value = window.location.origin + "/print";

  $("type").addEventListener("change", onTypeChange);
  $("refresh-formats").addEventListener("click", () => loadFormats(true));
  $("send").addEventListener("click", onSend);
  $("clear-text").addEventListener("click", () => { $("text-box").value = ""; $("subject").value = ""; $("text-box").focus(); });

  $("benco-add").addEventListener("click", () => addBencoRow());
  $("mouser-add").addEventListener("click", () => addMouserRow());
  $("digikey-add").addEventListener("click", () => addDigikeyRow());
  $("todo-add").addEventListener("click", () => addTodoRow());
  $("todo-add-header").addEventListener("click", () => addTodoRow("", true, false));
  $("benco-tax").addEventListener("input", recalcBencoTotal);
  $("mouser-shipping").addEventListener("input", recalcMouserTotal);
  $("mouser-tax").addEventListener("input", recalcMouserTotal);
  $("digikey-shipping").addEventListener("input", recalcDigikeyTotal);
  $("digikey-tax").addEventListener("input", recalcDigikeyTotal);
  $("file-input").addEventListener("change", onFileChosen);

  // Two remembered taglines: the receipt + both BOM panels share SCOPE_RECEIPT,
  // the to-do list uses SCOPE_TODO. Each field pre-fills from its scope, and its
  // ★ writes back to that scope. The generated panels wire their own ★.
  const receiptClosing = rememberedDefault(SCOPE_RECEIPT, "closing") || "";
  for (const id of ["benco-closing", "mouser-closing", "digikey-closing"]) {
    $(id).value = receiptClosing;
    wireDefaultStar($(id + "-star"), $(id), SCOPE_RECEIPT, "closing");
  }
  $("todo-closing").value = rememberedDefault(SCOPE_TODO, "closing") || "";
  wireDefaultStar($("todo-closing-star"), $("todo-closing"), SCOPE_TODO, "closing");

  if (window.EXCEL_AVAILABLE) {
    $("benco-import").addEventListener("click", importBenco);
    $("benco-export").addEventListener("click", exportBenco);
    $("mouser-import").addEventListener("click", importMouser);
    $("mouser-export").addEventListener("click", exportMouser);
    $("digikey-import").addEventListener("click", importDigikey);
    $("digikey-export").addEventListener("click", exportDigikey);
    $("todo-import").addEventListener("click", importTodo);
    $("todo-export").addEventListener("click", exportTodo);
  } else {
    for (const el of document.querySelectorAll(".excel-only")) el.classList.add("hidden");
  }

  addBencoRow();   // start each table with one blank row, like the desktop
  addDigikeyRow();
  addMouserRow();
  addTodoRow();
  onTypeChange();  // the first server-rendered option is the default selection

  // The <select> already arrived populated (rendered server-side), so this is
  // about the FIELD LISTS, which is what the generated panels are built from -
  // and it picks up any template dropped in since the page was loaded.
  loadFormats();
}

document.addEventListener("DOMContentLoaded", init);
