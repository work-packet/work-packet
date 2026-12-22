// Builds dash-layout.pptx: the proposed dash layout from docs/dash-ux-review.md.
// Run: NODE_PATH=<dir with pptxgenjs> node make_deck.js
const path = require("path");
const pptxgen = require("pptxgenjs");
const { applyTheme } = require(process.env.PPTX_SKILL + "/scripts/apply_theme.js");

const THEME = {
  name: "wpk dash review",
  headFontFace: "Calibri",
  bodyFontFace: "Calibri",
  colors: {
    dk1: "1F2328", lt1: "FFFFFF", dk2: "5B636E", lt2: "F2F4F7",
    accent1: "B42318", // red: failed / blocked
    accent2: "B54708", // amber: waiting on you
    accent3: "1D4ED8", // blue: running
    accent4: "067647", // green: finished, unread
    accent5: "98A2B3", // grey: stale / idle
    accent6: "0E7490", // teal: annotations
    hlink: "1D4ED8", folHlink: "6941C6",
  },
};
const HEX = THEME.colors;

const pres = new pptxgen();
pres.layout = "LAYOUT_WIDE"; // 13.333 x 7.5
pres.theme = { headFontFace: THEME.headFontFace, bodyFontFace: THEME.bodyFontFace };
pres.title = "wpk dash: proposed layout";
const C = pres.SchemeColor;
const RED = C.accent1, AMBER = C.accent2, BLUE = C.accent3, GREEN = C.accent4, GREY = C.accent5, TEAL = C.accent6;

pres.defineSlideMaster({
  title: "TITLE",
  background: { color: C.text1 },
  objects: [
    { placeholder: { options: { name: "title", type: "title", x: 0.8, y: 2.3, w: 11.7, h: 1.4, fontSize: 44, bold: true, color: C.background1, valign: "bottom", align: "left", margin: 0 }, text: "" } },
    { placeholder: { options: { name: "body", type: "body", x: 0.8, y: 3.9, w: 11.7, h: 1.2, fontSize: 20, color: C.accent5, valign: "top", margin: 0 }, text: "" } },
  ],
});
pres.defineSlideMaster({
  title: "CONTENT",
  background: { color: C.background1 },
  slideNumber: { x: 12.4, y: 7.05, w: 0.5, h: 0.3, fontSize: 10, color: C.text2, align: "right" },
  objects: [
    { placeholder: { options: { name: "title", type: "title", x: 0.5, y: 0.3, w: 12.3, h: 0.75, fontSize: 32, bold: true, color: C.text1, valign: "middle", margin: 0 }, text: "" } },
  ],
});

// ---------- drawing helpers ----------
let nobj = 0;
const id = (p) => `${p}-${++nobj}`;
function box(s, x, y, w, h, o = {}) {
  s.addShape(o.radius ? pres.shapes.ROUNDED_RECTANGLE : pres.shapes.RECTANGLE, {
    x, y, w, h, objectName: id(o.name || "box"),
    fill: o.fill ? { color: o.fill } : { type: "none" },
    line: o.line ? { color: o.line, width: o.lw || 0.75, dashType: o.dash || "solid" } : { type: "none" },
    ...(o.radius ? { rectRadius: o.radius } : {}),
  });
}
function txt(s, text, x, y, w, h, o = {}) {
  s.addText(text, {
    x, y, w, h, isTextBox: true, objectName: id(o.name || "text"),
    fontSize: o.size || 12, color: o.color || C.text1, bold: !!o.bold, italic: !!o.italic,
    align: o.align || "left", valign: o.valign || "middle", margin: o.margin ?? 0.04,
    fit: "none", wrap: o.wrap ?? true, fontFace: o.mono ? "Courier New" : undefined,
    ...(o.fill ? { fill: { color: o.fill } } : {}),
  });
}
function pill(s, label, x, y, color, w = 0.72) {
  box(s, x, y, w, 0.24, { fill: color, radius: 0.12, name: "pill" });
  txt(s, label, x, y, w, 0.24, { size: 10, bold: true, color: C.background1, align: "center", margin: 0 });
}
function btn(s, label, x, y, w = 0.68, primary = false) {
  box(s, x, y, w, 0.28, { fill: primary ? C.text1 : C.background1, line: primary ? null : GREY, radius: 0.05, name: "button" });
  txt(s, label, x, y, w, 0.28, { size: 10, color: primary ? C.background1 : C.text1, align: "center", margin: 0 });
}
function marker(s, n, x, y) { // numbered annotation dot on a wireframe
  s.addShape(pres.shapes.OVAL, { x, y, w: 0.3, h: 0.3, fill: { color: TEAL }, line: { color: C.background1, width: 1.5 }, objectName: id("marker") });
  txt(s, String(n), x, y, 0.3, 0.3, { size: 11, bold: true, color: C.background1, align: "center", margin: 0 });
}
function notes(s, x, y, w, items, gap = 0.95) { // annotation list beside a wireframe
  items.forEach(([head, body], i) => {
    const yy = y + i * gap;
    marker(s, i + 1, x, yy);
    txt(s, head, x + 0.42, yy - 0.04, w - 0.42, 0.34, { size: 14, bold: true });
    txt(s, body, x + 0.42, yy + 0.3, w - 0.42, gap - 0.36, { size: 12, color: C.text2, valign: "top" });
  });
}
function frame(s, x, y, w, h, url) { // browser-ish window around a wireframe
  box(s, x, y, w, h, { fill: C.background1, line: GREY, lw: 1, name: "window" });
  box(s, x, y, w, 0.3, { fill: C.background2, name: "window-bar" });
  [0, 1, 2].forEach((i) => s.addShape(pres.shapes.OVAL, { x: x + 0.12 + i * 0.17, y: y + 0.1, w: 0.1, h: 0.1, fill: { color: GREY }, line: { type: "none" }, objectName: id("dot") }));
  txt(s, url, x + 0.7, y, w - 0.8, 0.3, { size: 10, color: C.text2, mono: true });
}
function header(s, x, y, w) { // the proposed global header: jump box + status strip
  box(s, x, y, w, 0.42, { fill: C.text1, name: "app-header" });
  txt(s, "wpk", x + 0.12, y, 0.6, 0.42, { size: 14, bold: true, color: C.background1 });
  box(s, x + 0.75, y + 0.07, 3.1, 0.28, { fill: C.background1, radius: 0.05, name: "jump-box" });
  txt(s, "Ctrl-K  Jump to packet, project, board…", x + 0.82, y + 0.07, 3.0, 0.28, { size: 10, color: C.text2 });
  txt(s, [
    { text: "● ", options: { color: "4ADE80" } },
    { text: "pool running · cores 0/4 · today $113 · quota 49% (resets 2d19h)", options: { color: C.background1 } },
  ], x + w - 5.0, y, 4.9, 0.42, { size: 10, align: "right" });
}
function panelHead(s, label, count, color, x, y, w) {
  txt(s, [{ text: label, options: { bold: true, color } }, { text: "  " + count, options: { color: C.text2 } }], x + 0.08, y, w - 0.16, 0.32, { size: 12 });
  box(s, x + 0.08, y + 0.33, w - 0.16, 0.01, { fill: C.background2, name: "rule" });
}
function wfRow(s, x, y, w, kind, color, name, sub, action, primary = true) {
  pill(s, kind, x + 0.08, y + 0.06, color, 0.86);
  txt(s, name, x + 0.98, y + 0.04, w - 0.98 - 0.78, 0.28, { size: 11, bold: true, color: C.accent3, wrap: false });
  txt(s, sub, x + 0.08, y + 0.32, w - 0.16 - 0.74, 0.22, { size: 10, color: C.text2, wrap: false });
  if (action) btn(s, action, x + w - 0.74, y + 0.12, 0.66, primary);
}

// ---------- 1. title ----------
pres.addSection({ title: "Intro" });
let s = pres.addSlide({ masterName: "TITLE", sectionTitle: "Intro" });
s.addText("wpk dash: a proposed layout", { placeholder: "title" });
s.addText("Act, Watch, Review on one screen. Activity in time order. Everything else one click away.\nCompanion to docs/dash-ux-review.md · draft 2026-12-05", { placeholder: "body" });
s.addNotes("Review deck for the dash redesign proposal. Each layout slide is a wireframe, not a mockup: positions and grouping matter, styling does not.");

// ---------- 2. today ----------
s = pres.addSlide({ masterName: "CONTENT", sectionTitle: "Intro" });
s.addText("Today, every page is 3 to 6 screens tall", { placeholder: "title" });
const stats = [
  ["3.7", "screens to scroll the Overview", "3,666 px at a 1000 px viewport"],
  ["125", "buttons on the Overview", "7 per REVIEW row"],
  ["36", "rows in Needs you, of 8 kinds", "4 of them block work; the tile says 14"],
  ["484", "inbox cards on /b/main", "the board page is 5,902 px tall"],
];
stats.forEach(([n, a, b], i) => {
  const x = 0.5 + (i % 2) * 3.55, y = 1.35 + Math.floor(i / 2) * 2.25;
  box(s, x, y, 3.35, 2.05, { fill: C.background2, radius: 0.08, name: "stat-card" });
  txt(s, n, x + 0.25, y + 0.15, 3.0, 0.95, { size: 54, bold: true, color: i === 1 || i === 2 ? AMBER : C.text1 });
  txt(s, a, x + 0.25, y + 1.1, 3.0, 0.4, { size: 15, bold: true });
  txt(s, b, x + 0.25, y + 1.5, 3.0, 0.4, { size: 12, color: C.text2 });
});
txt(s, "Target: Home fits one screen · ≤ 40 buttons · every count links to a list of exactly that length", 0.5, 6.0, 6.9, 0.7, { size: 14, bold: true, color: TEAL, valign: "top" });
// screenshots: overview (1600x3666) and board (1600x5902), both scaled to 5.55" tall
const IMH = 5.55;
s.addImage({ path: path.join(__dirname, "home-today.png"), x: 7.9, y: 1.35, h: IMH, w: IMH * 1600 / 3666, objectName: "overview-today", altText: "Today's Overview page, full height" });
s.addImage({ path: path.join(__dirname, "board-today.png"), x: 10.85, y: 1.35, h: IMH, w: IMH * 1600 / 5902, objectName: "board-today", altText: "Today's main board page, full height" });
box(s, 7.9, 1.35, IMH * 1600 / 3666, IMH, { line: GREY, name: "img-border" });
box(s, 10.85, 1.35, IMH * 1600 / 5902, IMH, { line: GREY, name: "img-border" });
// the fold line: 1000 px of each page
box(s, 7.9, 1.35 + IMH * 1000 / 3666, IMH * 1600 / 3666, 0.02, { fill: RED, name: "fold-line" });
box(s, 10.85, 1.35 + IMH * 1000 / 5902, IMH * 1600 / 5902, 0.02, { fill: RED, name: "fold-line" });
txt(s, "Overview", 7.9, 6.93, 0.85, 0.3, { size: 10, color: C.text2 });
txt(s, "/b/main", 10.85, 6.93, 0.7, 0.3, { size: 10, color: C.text2 });
txt(s, "Red line: the first screen", 8.75, 6.93, 1.9, 0.3, { size: 10, color: RED });
s.addNotes("Measured on the live dash, 1600x1000 viewport, 2026-12-05. The screenshots are the full pages scaled down; the red line is what you see without scrolling.");

// ---------- 3. four modes ----------
pres.addSection({ title: "Principles" });
s = pres.addSlide({ masterName: "CONTENT", sectionTitle: "Principles" });
s.addText("Group by what you're doing, not by where the data comes from", { placeholder: "title" });
const modes = [
  ["!", "Act", AMBER, "It is blocked on me", "Asks, requests, your turn, failures (red)", "Answer · Reply", "Home, left column"],
  [">", "Watch", BLUE, "It is running", "Running steps, studio, jobs, next up, live sessions", "Open", "Home, middle column"],
  ["✓", "Review", GREEN, "It finished; I haven't read it", "Review, done, finished jobs", "Review (side panel)", "Home, right column"],
  ["~", "Tidy", GREY, "Housekeeping", "Stale, not saved, unreadable, inbox triage", "Plan · Hand off · Close", "Tidy page, count on Home"],
];
modes.forEach(([icon, name, col, q, what, act, where], i) => {
  const x = 0.5 + i * 3.1, y = 1.35, w = 2.9;
  box(s, x, y, w, 4.45, { fill: C.background2, radius: 0.08, name: "mode-card" });
  s.addShape(pres.shapes.OVAL, { x: x + 0.25, y: y + 0.3, w: 0.7, h: 0.7, fill: { color: col }, line: { type: "none" }, objectName: id("mode-icon") });
  txt(s, icon, x + 0.25, y + 0.3, 0.7, 0.7, { size: 24, bold: true, color: C.background1, align: "center", margin: 0 });
  txt(s, name, x + 1.1, y + 0.3, 1.7, 0.7, { size: 26, bold: true, color: col });
  txt(s, q, x + 0.25, y + 1.2, w - 0.5, 0.45, { size: 15, bold: true, italic: true });
  const rows = [["Holds", what], ["Main action", act], ["Lives on", where]];
  rows.forEach(([k, v], j) => {
    txt(s, k.toUpperCase(), x + 0.25, y + 1.8 + j * 0.85, w - 0.5, 0.25, { size: 10, bold: true, color: C.text2 });
    txt(s, v, x + 0.25, y + 2.05 + j * 0.85, w - 0.5, 0.55, { size: 13, valign: "top" });
  });
});
txt(s, "Colour means one thing", 0.5, 6.05, 3.0, 0.35, { size: 14, bold: true });
[["Failed / blocked", RED], ["Waiting on you", AMBER], ["Running", BLUE], ["Finished, unread", GREEN], ["Stale / idle", GREY]].forEach(([l, c], i) => {
  const x = 0.5 + i * 2.05;
  s.addShape(pres.shapes.OVAL, { x, y: 6.52, w: 0.24, h: 0.24, fill: { color: c }, line: { type: "none" }, objectName: id("swatch") });
  txt(s, l, x + 0.32, 6.46, 1.7, 0.36, { size: 12 });
});
txt(s, "Nothing else is coloured.", 10.75, 6.46, 2.1, 0.36, { size: 12, italic: true, color: C.text2 });
s.addNotes("Today amber is on ASKS, REQUEST, YOUR TURN, STALE and NOT SAVED: 22 of 36 rows. Under this scheme only Act items are amber, and stale work is grey.");

// ---------- 4. navigation ----------
s = pres.addSlide({ masterName: "CONTENT", sectionTitle: "Principles" });
s.addText("Navigation: seven entries plus boards, and a jump box on every page", { placeholder: "title" });
function sidebar(s, x, y, title, items) {
  txt(s, title, x, y, 2.6, 0.35, { size: 14, bold: true });
  box(s, x, y + 0.45, 2.6, 5.0, { fill: C.background2, radius: 0.06, name: "sidebar" });
  items.forEach(([label, style, badge], i) => {
    const yy = y + 0.6 + i * 0.3;
    const color = style === "dim" ? C.accent5 : style === "head" ? C.text2 : C.text1;
    txt(s, label, x + (style === "board" ? 0.3 : 0.15), yy, 1.9, 0.28, { size: 11, color, bold: style === "head" || style === "new" });
    if (badge) txt(s, badge, x + 2.0, yy, 0.5, 0.28, { size: 10, color: style === "new" ? TEAL : C.text2, align: "right" });
  });
}
sidebar(s, 0.5, 1.3, "Today", [
  ["Overview", "", "81"], ["All packets"], ["Closed"], ["Backlog"], ["Brief"], ["Statistics"], ["DFM runs"], ["Scheduler"],
  ["Settings"], ["Console"], ["Inbox", "dim"], ["Outbox", "dim"], ["BOARDS", "head"], ["main", "board", "1 · 13"],
  ["edapack", "board", "3 · 7"], ["…11 more", "board"],
]);
sidebar(s, 3.5, 1.3, "Proposed", [
  ["Home", "new", "Act 5"], ["Activity", "new", "new"], ["Packets", "", "views"], ["Inbox", "", "484"], ["Tidy", "", "17"],
  ["Insights", ""], ["System", ""], ["BOARDS", "head"], ["psstools", "board", "4"], ["featherweight-hdl", "board", "4"],
  ["edapack", "board", "3"], ["fvutils", "board", "2"], ["main", "board", "1"], ["8 quiet ▸", "board"],
]);
const nav = [
  ["Packets", "All packets with saved views: Running, Needs you, Failed, Stale, Closed, Backlog."],
  ["Insights", "Statistics, spend and tokens, DFM runs, the full Boards table, Brief."],
  ["System", "Scheduler, Settings, Console, Connections. The two switches now on the Overview move here."],
  ["Boards", "Sorted by what needs you; boards with nothing to show fold into “8 quiet”."],
  ["Jump box", "Ctrl-K or / on every page: packets, projects, boards, and commands (“snooze all stale”)."],
];
nav.forEach(([h, b], i) => {
  const y = 1.75 + i * 1.0;
  txt(s, h, 6.7, y, 6.1, 0.35, { size: 15, bold: true });
  txt(s, b, 6.7, y + 0.35, 6.1, 0.6, { size: 13, color: C.text2, valign: "top" });
});
s.addNotes("Greyed-out entries that are not empty (Inbox shows grey with 484 items) are replaced by entries with counts. The duplicate row of board chips on the Overview goes away.");

// ---------- 5. home ----------
pres.addSection({ title: "Layouts" });
s = pres.addSlide({ masterName: "CONTENT", sectionTitle: "Layouts" });
s.addText("Home: everything that needs a decision, on one screen", { placeholder: "title" });
{
  const X = 0.5, Y = 1.2, W = 9.15, H = 5.95;
  frame(s, X, Y, W, H, "127.0.0.1:7878/");
  header(s, X, Y + 0.3, W);
  const cy = Y + 0.85, ch = 3.0, cw = (W - 0.4) / 3;
  const cols = [X + 0.1, X + 0.2 + cw, X + 0.3 + 2 * cw];
  cols.forEach((cx) => box(s, cx, cy, cw, ch, { line: C.background2, lw: 1, radius: 0.04, name: "panel" }));
  // Act
  panelHead(s, "ACT", "5 · oldest 6d", AMBER, cols[0], cy, cw);
  [["ASKS", "dv-solve-synth…", "main · push finished branch · 6d"],
   ["ASKS", "fw-hdl-xls", "featherweight-hdl · 3 questions"],
   ["ASKS", "pssc-gen-enh", "psstools · 2 questions"],
   ["REQUEST", "fw-des", "needs dv-solve-synth-features"],
   ["YOUR TURN", "pssc-debug", "Claude is waiting · 2h"]].forEach(([k, n, sub], i) =>
    wfRow(s, cols[0], cy + 0.4 + i * 0.52, cw, k, AMBER, n, sub, k === "YOUR TURN" ? "Reply" : "Answer"));
  // Watch
  panelHead(s, "WATCH", "3 live · 0 queued", BLUE, cols[1], cy, cw);
  [["STUDIO", "dv-flow-simben…", "fvutils · you · 12m"],
   ["STUDIO", "dv-solve-resear…", "fvutils · you · 40m"],
   ["YOURS", "fw-wb-dma", "hand it back when done"]].forEach(([k, n, sub], i) =>
    wfRow(s, cols[1], cy + 0.4 + i * 0.52, cw, k, BLUE, n, sub, "Open", false));
  txt(s, "NEXT UP", cols[1] + 0.08, cy + 1.98, cw - 0.16, 0.24, { size: 10, bold: true, color: C.text2 });
  txt(s, "Nothing queued or asleep", cols[1] + 0.08, cy + 2.2, cw - 0.16, 0.24, { size: 10, color: C.text2 });
  txt(s, "LIVE SESSIONS", cols[1] + 0.08, cy + 2.45, cw - 0.16, 0.24, { size: 10, bold: true, color: C.text2 });
  txt(s, "8bd8138b · pssc-debug · running 2h", cols[1] + 0.08, cy + 2.67, cw - 0.16, 0.24, { size: 10 });
  // Review
  panelHead(s, "REVIEW", "13 unread", GREEN, cols[2], cy, cw);
  [["NEW", "pssc-debug", "Phase A closed · 1h · $67"],
   ["NEW", "pssc-requests…", "pssc 0.5.0 · 18h · $30"],
   ["NEW", "fw-hdl-sync", "eth-plan.md written · 20h"],
   ["NEW", "psslift-setup", "CI test fails · 1d · $6"]].forEach(([k, n, sub], i) =>
    wfRow(s, cols[2], cy + 0.4 + i * 0.52, cw, k, GREEN, n, sub, "Review", false));
  txt(s, "9 more →", cols[2] + 0.08, cy + 2.5, cw - 0.16, 0.3, { size: 11, color: C.accent3 });
  // Activity strip
  const ay = cy + ch + 0.12, ah = 1.35;
  box(s, X + 0.1, ay, W - 0.2, ah, { line: C.background2, lw: 1, radius: 0.04, name: "panel" });
  txt(s, "RECENT ACTIVITY · last 24h", X + 0.18, ay, 3.5, 0.32, { size: 12, bold: true });
  txt(s, "all boards ▾    all kinds ▾    Open feed →", X + W - 4.1, ay, 3.9, 0.32, { size: 10, color: C.accent3, align: "right" });
  [["22:40", GREEN, "pssc-debug", "step 920 finished · Phase A of the C-engine catch-up closed"],
   ["20:13", AMBER, "pssc-debug", "Claude (terminal) turn finished · waiting for you"],
   ["15:02", GREEN, "fw-hdl-sync", "task 4 report · eth-plan.md written (506 lines)"]].forEach(([t, c, p, e], i) => {
    const yy = ay + 0.36 + i * 0.31;
    txt(s, t, X + 0.18, yy, 0.6, 0.28, { size: 10, color: C.text2, mono: true });
    s.addShape(pres.shapes.OVAL, { x: X + 0.85, y: yy + 0.09, w: 0.1, h: 0.1, fill: { color: c }, line: { type: "none" }, objectName: id("dot") });
    txt(s, p, X + 1.02, yy, 1.5, 0.28, { size: 10, bold: true, color: C.accent3 });
    txt(s, e, X + 2.5, yy, W - 2.8, 0.28, { size: 10 });
  });
  // Boards roll-up + tidy
  const by = ay + ah + 0.1;
  txt(s, [
    { text: "BOARDS  ", options: { bold: true } },
    { text: "psstools ●4 · featherweight-hdl ●4 · edapack ●3 · fvutils ●2 · main ●1 · 8 quiet", options: { color: C.text2 } },
  ], X + 0.18, by, 6.2, 0.32, { size: 10 });
  box(s, X + W - 2.75, by + 0.02, 2.55, 0.28, { fill: C.background2, radius: 0.05, name: "tidy-chip" });
  txt(s, "Tidy: 15 stale · 2 unsaved →", X + W - 2.75, by + 0.02, 2.55, 0.28, { size: 10, align: "center", margin: 0 });
  // markers
  marker(s, 1, X + W - 0.35, Y + 0.6);
  marker(s, 2, cols[0] + cw - 0.4, cy + 0.02);
  marker(s, 3, cols[1] + cw - 0.4, cy + 0.02);
  marker(s, 4, cols[2] + cw - 0.4, cy + 0.02);
  marker(s, 5, X + 3.0, ay + 0.01);
  marker(s, 6, X + 6.45, by + 0.01);
}
notes(s, 9.95, 1.3, 2.9, [
  ["Status strip", "Pool, cores, spend and quota on one line, on every page."],
  ["Act", "Only what blocks work, oldest first. One button each."],
  ["Watch", "Running, studio, next up and live sessions, with elapsed time."],
  ["Review", "Finished and unread. Review opens the report in a side panel."],
  ["Activity", "Last 24 h of the Activity feed, fixed height."],
  ["Roll-ups", "Boards on one line; stale and unsaved go to Tidy."],
], 0.95);
s.addNotes("Each panel has a fixed height and scrolls inside itself; the page does not grow with the data. The numbers are from the live dash on 2026-12-05. The sidebar is left out of the wireframe; see the navigation slide.");

// ---------- 6. row anatomy ----------
s = pres.addSlide({ masterName: "CONTENT", sectionTitle: "Layouts" });
s.addText("One main action per row; the rest go in a menu", { placeholder: "title" });
txt(s, "TODAY · a REVIEW row", 0.5, 1.3, 6, 0.3, { size: 12, bold: true, color: C.text2 });
{
  const y = 1.7;
  box(s, 0.5, y, 12.3, 0.62, { line: GREY, radius: 0.05, name: "row-today" });
  box(s, 0.62, y + 0.2, 0.2, 0.2, { line: GREY, name: "checkbox" });
  pill(s, "REVIEW", 0.95, y + 0.19, GREEN);
  txt(s, "fw-hdl-sync", 1.75, y + 0.15, 1.2, 0.32, { size: 12, bold: true, color: C.accent3 });
  txt(s, "eth-plan.md written (506 lines, E0–E8 steps); refere… · 20h · task 4", 2.95, y + 0.15, 4.4, 0.32, { size: 11 });
  ["Open", "Done", "Close…", "Next…", "Open ▾", "×", "Snooze"].forEach((b, i) => btn(s, b, 7.45 + i * 0.75, y + 0.17, b === "×" ? 0.35 : 0.68));
  txt(s, "7 buttons of equal weight; the summary is cut short", 7.45, y + 0.68, 5.3, 0.3, { size: 11, italic: true, color: RED });
}
txt(s, "PROPOSED", 0.5, 2.95, 6, 0.3, { size: 12, bold: true, color: C.text2 });
{
  const y = 3.35;
  box(s, 0.5, y, 12.3, 0.62, { line: GREY, radius: 0.05, name: "row-new" });
  pill(s, "NEW", 0.65, y + 0.19, GREEN);
  txt(s, "fw-hdl-sync", 1.5, y + 0.15, 1.2, 0.32, { size: 12, bold: true, color: C.accent3 });
  txt(s, "eth-plan.md written (506 lines, E0–E8 steps); reference is eth_mac_1g_fifo; next: E0 bring-up", 2.7, y + 0.15, 7.4, 0.32, { size: 11 });
  txt(s, "20h ago", 10.15, y + 0.15, 0.85, 0.32, { size: 11, color: C.text2, align: "right" });
  btn(s, "Review", 11.1, y + 0.17, 0.85, true);
  btn(s, "⋯", 12.05, y + 0.17, 0.5);
  // overflow menu
  box(s, 10.75, y + 0.55, 1.85, 1.95, { fill: C.background1, line: GREY, radius: 0.04, name: "menu" });
  ["Mark done", "Next task…", "Close…", "Open in VS Code", "Snooze ▸"].forEach((m, i) =>
    txt(s, m, 10.85, y + 0.62 + i * 0.36, 1.7, 0.32, { size: 11 }));
}
const rules = [
  ["Main action by row kind", "Act → Answer or Reply. Watch → Open. Review → Review. Tidy → Plan."],
  ["Full text on hover", "No unexplained “…”. Clicking a row expands it in place."],
  ["Bulk only when ticked", "The bulk bar appears when you tick rows, as on All packets today."],
  ["Keys", "j / k move · Enter opens · a answer · s snooze · x tick · e mark seen."],
];
rules.forEach(([h, b], i) => {
  const x = 0.5 + (i % 2) * 5.0, y = 4.5 + Math.floor(i / 2) * 1.2;
  txt(s, h, x, y, 4.7, 0.35, { size: 15, bold: true });
  txt(s, b, x, y + 0.36, 4.7, 0.7, { size: 13, color: C.text2, valign: "top" });
});
s.addNotes("Across the Overview this takes about 125 buttons down to about 40.");

// ---------- 7. activity ----------
s = pres.addSlide({ masterName: "CONTENT", sectionTitle: "Layouts" });
s.addText("Activity (new): what happened, in time order, in one place", { placeholder: "title" });
{
  const X = 0.5, Y = 1.2, W = 9.15, H = 5.95;
  frame(s, X, Y, W, H, "127.0.0.1:7878/activity?board=psstools");
  header(s, X, Y + 0.3, W);
  const fy = Y + 0.85;
  txt(s, "Activity", X + 0.15, fy, 1.5, 0.4, { size: 18, bold: true });
  [["psstools ×", true], ["kinds ▾", false], ["needs me", false], ["last 7 days ▾", false]].forEach(([f, on], i) => {
    const fx = X + 1.75 + i * 1.3;
    box(s, fx, fy + 0.06, 1.2, 0.28, { fill: on ? C.text1 : C.background1, line: on ? null : GREY, radius: 0.14, name: "filter-chip" });
    txt(s, f, fx, fy + 0.06, 1.2, 0.28, { size: 10, align: "center", margin: 0, color: on ? C.background1 : C.text1 });
  });
  let y = fy + 0.55;
  const day = (label) => { txt(s, label, X + 0.15, y, 3, 0.28, { size: 10, bold: true, color: C.text2 }); y += 0.3; };
  const ev = (t, kind, col, proj, e) => {
    txt(s, t, X + 0.15, y, 0.6, 0.3, { size: 10, color: C.text2, mono: true });
    pill(s, kind, X + 0.8, y + 0.03, col, 0.85);
    txt(s, proj, X + 1.75, y, 1.5, 0.3, { size: 10, bold: true, color: C.accent3 });
    txt(s, e, X + 3.25, y, W - 3.4, 0.3, { size: 10 });
    y += 0.34;
  };
  day("TODAY · Sat 5 Dec");
  ev("22:40", "STEP", GREEN, "pssc-debug", "step 920 finished · Phase A of the C-engine catch-up closed (uncommitted)");
  ev("22:38", "REPORT", GREEN, "pssc-debug", "task 11 report written · $67.38");
  ev("20:13", "SESSION", AMBER, "pssc-debug", "Claude (terminal) 8bd8138b turn finished · waiting for you");
  // since-you-looked divider
  box(s, X + 0.15, y + 0.12, W - 0.3, 0.02, { fill: TEAL, name: "seen-divider" });
  txt(s, "since you last looked (18:05)", X + W - 2.85, y - 0.02, 2.6, 0.28, { size: 10, bold: true, color: TEAL, align: "right", fill: C.background1 });
  y += 0.3;
  ev("17:20", "JOB", BLUE, "pssc-debug", "make sim started in the packet folder");
  ev("04:15", "ASK", AMBER, "pssc-gen-enh", "2 questions: import API docs / memory access");
  day("FRI 4 DEC");
  ev("21:58", "STEP", GREEN, "pssc-requests-py", "pssc 0.5.0 (untagged, unpushed) · task 3 complete");
  ev("19:02", "FAILED", RED, "psslift-setup", "CI test fails: pspparser Cython build under pip isolation");
  ev("11:47", "SCHED", GREY, "psstools", "pool mode running · 0 waiting");
  marker(s, 1, X + 6.8, fy + 0.06);
  marker(s, 2, X + 2.0, fy + 0.54);
  marker(s, 3, X + W - 3.2, fy + 1.85);
}
notes(s, 9.95, 1.3, 2.9, [
  ["Filters in the URL", "Board, project, kind, “needs me”, time range. A filtered view can be bookmarked."],
  ["One stream", "Steps, reports, asks, harness turns, jobs, scheduler and DFM runs, merged."],
  ["Since you last looked", "A divider from the seen state the board already keeps."],
  ["Reused per project", "The same feed, filtered, is the Activity tab on project and packet pages."],
], 1.25);
s.addNotes("This answers the question behind the complaint: what happened recently. Today the answer is spread over attention-row ages, the Boards Last step column, the sessions table and each packet's log.");

// ---------- 8. board ----------
s = pres.addSlide({ masterName: "CONTENT", sectionTitle: "Layouts" });
s.addText("Board: packets only; the inbox becomes a link", { placeholder: "title" });
s.addImage({ path: path.join(__dirname, "board-today.png"), x: 0.5, y: 1.3, h: 5.6, w: 5.6 * 1600 / 5902, objectName: "board-today-thumb", altText: "Today's main board, full height" });
box(s, 0.5, 1.3, 5.6 * 1600 / 5902, 5.6, { line: GREY, name: "img-border" });
txt(s, "Today: 6 screens, almost all inbox", 0.5, 6.92, 1.9, 0.45, { size: 10, color: C.text2, valign: "top" });
{
  const X = 2.65, Y = 1.2, W = 10.2, H = 4.2;
  frame(s, X, Y, W, H, "127.0.0.1:7878/b/main");
  header(s, X, Y + 0.3, W);
  const hy = Y + 0.85;
  txt(s, "main", X + 0.15, hy, 1.2, 0.4, { size: 18, bold: true });
  box(s, X + 1.3, hy + 0.06, 2.1, 0.28, { fill: C.background2, radius: 0.14, name: "inbox-chip" });
  txt(s, "Inbox 484 · triage →", X + 1.3, hy + 0.06, 2.1, 0.28, { size: 10, align: "center", margin: 0 });
  const cols = [["NEEDS YOU", "1", AMBER, [["dv-solve-synth-feat…", "Asks: push branch"]]],
    ["WORKING", "0", BLUE, []], ["WAITING", "0", BLUE, []],
    ["PARKED", "5", GREY, [["fw-hdl", "paused · request"], ["notes", "not started"], ["task2", "not started"]]],
    ["DONE · 7 days", "6", GREEN, [["dvs-enh", "done · 2d"], ["e7-1", "done · 5d"], ["solver-research", "done · 6d"]]]];
  let cx = X + 0.15;
  const cy = hy + 0.5;
  cols.forEach(([name, n, col, cards]) => {
    const empty = cards.length === 0, cw = empty ? 0.8 : 2.1;
    box(s, cx, cy, cw, H - 1.45, { fill: C.background2, radius: 0.05, name: "kanban-col" });
    if (empty) {
      txt(s, name + "\n" + n, cx, cy + 0.1, cw, H - 1.65, { size: 10, bold: true, color: C.text2, align: "center", valign: "top" });
    } else {
      txt(s, [{ text: name, options: { bold: true, color: col } }, { text: "  " + n, options: { color: C.text2 } }], cx + 0.08, cy + 0.04, cw - 0.16, 0.3, { size: 11 });
      cards.forEach(([t, sub], i) => {
        const yy = cy + 0.4 + i * 0.6;
        box(s, cx + 0.08, yy, cw - 0.16, 0.52, { fill: C.background1, line: C.background2, radius: 0.04, name: "card" });
        txt(s, t, cx + 0.14, yy + 0.02, cw - 0.28, 0.26, { size: 10, bold: true, color: C.accent3, wrap: false });
        txt(s, sub, cx + 0.14, yy + 0.25, cw - 0.28, 0.24, { size: 10, color: C.text2, wrap: false });
      });
      if (name.startsWith("PARKED")) txt(s, "2 more →", cx + 0.1, cy + 2.2, 1.5, 0.25, { size: 10, color: C.accent3 });
      if (name.startsWith("DONE")) txt(s, "older →", cx + 0.1, cy + 2.2, 1.5, 0.25, { size: 10, color: C.accent3 });
    }
    cx += cw + 0.12;
  });
  marker(s, 1, X + 3.5, hy + 0.05);
  marker(s, 2, X + 2.55 + 0.25, cy + 2.3);
  marker(s, 3, cx - 0.5, cy - 0.15);
}
[["Inbox is a link", "484 to-dos go to the Inbox page, filtered to this board. The board shows packets."],
 ["Empty columns shrink", "Working and Waiting become narrow labelled strips when empty."],
 ["Done is recent", "Last 7 days, with a link to older."]].forEach(([h, b], i) => {
  const x = 2.65 + i * 3.45;
  marker(s, i + 1, x, 5.65);
  txt(s, h, x + 0.42, 5.6, 2.9, 0.36, { size: 14, bold: true });
  txt(s, b, x + 0.42, 5.97, 2.95, 0.95, { size: 12, color: C.text2, valign: "top" });
});
s.addNotes("The thumbnail on the left is today's /b/main at full height. Proposed: the same board fits in one screen.");

// ---------- 9. project / packet ----------
s = pres.addSlide({ masterName: "CONTENT", sectionTitle: "Layouts" });
s.addText("Project page: where it stands, in the header; history in tabs", { placeholder: "title" });
{
  const X = 0.5, Y = 1.2, W = 9.15, H = 5.95;
  frame(s, X, Y, W, H, "127.0.0.1:7878/p/pssc-debug");
  header(s, X, Y + 0.3, W);
  // sticky header
  const hy = Y + 0.8;
  box(s, X + 0.08, hy, W - 0.16, 1.32, { fill: C.background2, radius: 0.04, name: "sticky-header" });
  txt(s, "psstools / pssc-debug", X + 0.2, hy + 0.06, 3.5, 0.26, { size: 10, color: C.text2 });
  txt(s, "pssc-debug", X + 0.2, hy + 0.3, 2.0, 0.4, { size: 18, bold: true });
  pill(s, "DONE", X + 2.0, hy + 0.38, GREEN, 0.7);
  txt(s, [
    { text: "Now: ", options: { color: C.text2 } }, { text: "nobody is on it", options: { bold: true } },
    { text: "    Next: ", options: { color: C.text2 } }, { text: "yours", options: { bold: true, color: AMBER } },
    { text: " (mark it done or hand it more)", options: {} },
  ], X + 0.2, hy + 0.72, 6.3, 0.32, { size: 13 });
  txt(s, "920 steps · 11 tasks (4 failed) · $1,091 total · last step 1h ago", X + 0.2, hy + 1.0, 6.3, 0.26, { size: 10, color: C.text2 });
  btn(s, "Mark done", X + W - 3.0, hy + 0.36, 1.1, true);
  btn(s, "Hand off…", X + W - 1.8, hy + 0.36, 1.0);
  btn(s, "⋯", X + W - 0.7, hy + 0.36, 0.45);
  // tabs
  const ty = hy + 1.42;
  const tabs = ["Summary", "Activity", "Timeline", "Tasks 11", "Sessions 1 live / 14", "Files", "Settings"];
  let tx = X + 0.2;
  tabs.forEach((t, i) => {
    const w = 0.075 * t.length + 0.35;
    txt(s, t, tx, ty, w, 0.32, { size: 11, bold: i === 0, color: i === 0 ? C.text1 : C.text2, align: "center" });
    if (i === 0) box(s, tx, ty + 0.32, w, 0.03, { fill: C.text1, name: "tab-underline" });
    tx += w + 0.05;
  });
  box(s, X + 0.08, ty + 0.36, W - 0.16, 0.01, { fill: C.background2, name: "rule" });
  // banner
  const by = ty + 0.5;
  box(s, X + 0.15, by, W - 0.3, 0.36, { fill: C.background1, line: TEAL, radius: 0.04, name: "checkpoint-banner" });
  txt(s, "A draft checkpoint is ready (step 891).", X + 0.25, by, 4.5, 0.36, { size: 11 });
  txt(s, "Review · Accept", X + W - 1.95, by, 1.7, 0.36, { size: 11, bold: true, color: C.accent3, align: "right" });
  // summary + status
  const sy = by + 0.5, lw = 5.6;
  txt(s, "PSS actions now run from the WB DMA UVM bench over DPI-C on the C engine; Phase A closed (uncommitted)", X + 0.2, sy, lw, 0.55, { size: 12, bold: true, valign: "top" });
  txt(s, "Batch 10 asked for the C engine to serve the whole host ABI that pyvm serves… more", X + 0.2, sy + 0.58, lw, 0.3, { size: 10, color: C.text2 });
  txt(s, "OPEN ITEMS · 5", X + 0.2, sy + 0.95, lw, 0.26, { size: 10, bold: true, color: AMBER });
  ["Untested: a C bench report made while a claim is still live", "Still refused on C at load: claims carried in buffers", "Nothing is committed; the owner commits rt-eng, be-bc, pssc"].forEach((o, i) =>
    txt(s, "• " + o, X + 0.2, sy + 1.2 + i * 0.27, lw, 0.27, { size: 10 }));
  txt(s, "▸ Decisions (6)   ▸ Deliverables (4)", X + 0.2, sy + 2.05, lw, 0.27, { size: 10, color: C.accent3 });
  const kx = X + lw + 0.4, kw = W - lw - 0.55;
  box(s, kx, sy, kw, 2.35, { line: C.background2, lw: 1, radius: 0.04, name: "status-panel" });
  txt(s, "STATUS", kx + 0.1, sy + 0.05, kw - 0.2, 0.26, { size: 10, bold: true, color: C.text2 });
  [["state", "COMPLETED"], ["step", "891"], ["owner", "mballance"], ["autonomy", "manual"], ["model", "claude-opus-5-5"], ["updated", "1h ago"], ["live session", "8bd8138b · 2h"]].forEach(([k, v], i) => {
    txt(s, k, kx + 0.1, sy + 0.32 + i * 0.28, 1.1, 0.27, { size: 10, color: C.text2 });
    txt(s, v, kx + 1.2, sy + 0.32 + i * 0.28, kw - 1.3, 0.27, { size: 10 });
  });
  marker(s, 1, X + 6.3, hy + 0.7);
  marker(s, 2, tx + 0.05, ty + 0.01);
  marker(s, 3, X + 4.3, by + 0.03);
  marker(s, 4, X + 1.6, sy + 0.93);
  marker(s, 5, kx + kw - 0.35, sy + 0.02);
}
notes(s, 9.95, 1.3, 2.9, [
  ["Sticky Now / Next", "Full size, always visible, with the main action next to it."],
  ["History in tabs", "Activity, timeline, tasks, sessions (live ones first) and files, each one click away."],
  ["Banners, not forms", "A draft checkpoint is a one-line banner instead of an open form."],
  ["Summary first", "Headline, first paragraph, open items. Decisions and deliverables fold away."],
  ["Status beside it", "The key/value block moves from y≈2,400 px to the first screen."],
], 1.08);
s.addNotes("The packet page uses the same frame. A root packet's page redirects to its project's Summary so the report is shown in one place. State files become a collapsed tree in the Files tab.");

// ---------- 10. order ----------
pres.addSection({ title: "Plan" });
s = pres.addSlide({ masterName: "CONTENT", sectionTitle: "Plan" });
s.addText("Eight steps, each shippable on its own", { placeholder: "title" });
const steps = [
  ["Split attention into Act / Review / Tidy", "S", "Home loses ~17 rows; blockers stand out"],
  ["One main button + ⋯ per row", "S", "~125 → ~40 buttons"],
  ["Watch column at the top", "S", "Live status on the first screen"],
  ["Inbox column → chip on boards", "S", "/b/main from 6 screens to 1"],
  ["Sticky Now / Next; fold report, sessions, files", "M", "Status without scrolling"],
  ["Activity feed + 24h strip + per-project tab", "M", "One place for “what happened”"],
  ["Status strip; Boards table → roll-up", "S", "Home fits one screen"],
  ["Jump box and keys", "M", "Search from any page"],
];
steps.forEach(([h, e, eff], i) => {
  const col = Math.floor(i / 4), row = i % 4;
  const x = 0.5 + col * 6.25, y = 1.3 + row * 1.38, w = 6.0;
  box(s, x, y, w, 1.2, { fill: C.background2, radius: 0.08, name: "step-card" });
  s.addShape(pres.shapes.OVAL, { x: x + 0.2, y: y + 0.3, w: 0.6, h: 0.6, fill: { color: C.text1 }, line: { type: "none" }, objectName: id("step-num") });
  txt(s, String(i + 1), x + 0.2, y + 0.3, 0.6, 0.6, { size: 20, bold: true, color: C.background1, align: "center", margin: 0 });
  txt(s, h, x + 1.0, y + 0.18, w - 1.9, 0.45, { size: 15, bold: true });
  txt(s, eff, x + 1.0, y + 0.62, w - 1.9, 0.4, { size: 13, color: C.text2 });
  box(s, x + w - 0.75, y + 0.42, 0.5, 0.36, { fill: e === "S" ? GREEN : BLUE, radius: 0.08, name: "effort" });
  txt(s, e, x + w - 0.75, y + 0.42, 0.5, 0.36, { size: 13, bold: true, color: C.background1, align: "center", margin: 0 });
});
txt(s, "S = small, M = medium. Re-measure after each step with shots.sh.", 0.5, 6.85, 8, 0.3, { size: 11, color: C.text2 });
s.addNotes("Ordered by scrolling removed per unit of effort. Steps 1 to 4 are mostly template changes on the existing data.");

// ---------- 11. questions ----------
s = pres.addSlide({ masterName: "CONTENT", sectionTitle: "Plan" });
s.addText("Decisions for you", { placeholder: "title" });
const qs = [
  ["Stale work", "Daily concern (badge on Home) or a weekly Tidy pass (sidebar badge only)?"],
  ["Old “waiting for you” sessions", "After N hours, does a waiting session stay in Act or move to Review?"],
  ["Review vs Done", "Merge into one “finished, unread” state? Only their menu actions differ."],
  ["Activity retention", "7 days on the page, older through filters: enough?"],
  ["The 484-item inbox", "Triage it once and auto-expire runner suggestions older than N days, or keep it as a store?"],
];
qs.forEach(([h, b], i) => {
  const y = 1.35 + i * 1.08;
  s.addShape(pres.shapes.OVAL, { x: 0.5, y: y + 0.08, w: 0.55, h: 0.55, fill: { color: TEAL }, line: { type: "none" }, objectName: id("q-num") });
  txt(s, String(i + 1), 0.5, y + 0.08, 0.55, 0.55, { size: 18, bold: true, color: C.background1, align: "center", margin: 0 });
  txt(s, h, 1.3, y, 11.5, 0.4, { size: 18, bold: true });
  txt(s, b, 1.3, y + 0.4, 11.5, 0.45, { size: 14, color: C.text2 });
});
s.addNotes("The same questions are in section 6 of docs/dash-ux-review.md.");

(async () => {
  const out = path.join(__dirname, "dash-layout.pptx");
  await pres.writeFile({ fileName: out });
  await applyTheme(out, THEME);
  console.log("wrote", out);
})();
