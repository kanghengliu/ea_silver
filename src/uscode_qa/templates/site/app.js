/* Statutory QA review — expert validation front end.
 *
 * Data lives in data/manifest.json plus one data/packet_<law>.json per statute,
 * so adding a statute is dropping a file and rebuilding the manifest. Answers
 * never leave the reviewer's browser until they choose to download them.
 */

const CHOICES = [
  { value: "yes", label: "Yes", key: "y", cls: "flag" },
  { value: "no", label: "No", key: "n", cls: "clean" },
  { value: "unsure", label: "Unsure", key: "u", cls: "unsure" },
];
const YES = "yes";

let manifest = null;
let packets = {};          // lawId -> packet, cached after first fetch
let current = null;        // { dataset, packet } while reviewing
let storageOK = true;

try {
  localStorage.setItem("__probe__", "1");
  localStorage.removeItem("__probe__");
} catch (e) {
  storageOK = false;
  document.getElementById("storage-banner").hidden = false;
}

/* ---------- storage ---------- */
const storeKey = (dataset) => `statute-qa-review::${dataset.law_id}::${dataset.packet_sha256}`;
const blank = () => ({ answers: {}, notes: {}, comment: "", seconds: 0, updated_at: null });
const memory = {};

function loadState(dataset) {
  const fresh = { index: 0, sourceTab: "provision", items: {}, started_at: new Date().toISOString() };
  if (!storageOK) return memory[dataset.law_id] || (memory[dataset.law_id] = fresh);
  try {
    const raw = localStorage.getItem(storeKey(dataset));
    return raw ? Object.assign(fresh, JSON.parse(raw)) : fresh;
  } catch (e) {
    return fresh;
  }
}

let state = null;
let saveTimer = null;

function markSaving() {
  const el = document.getElementById("savestate");
  el.dataset.state = "unsaved";
  el.textContent = storageOK ? "saving" : "not saved";
}

function save() {
  if (!current) return;
  if (!storageOK) {
    memory[current.dataset.law_id] = state;
    return;
  }
  clearTimeout(saveTimer);
  saveTimer = setTimeout(() => {
    try {
      localStorage.setItem(storeKey(current.dataset), JSON.stringify(state));
      const el = document.getElementById("savestate");
      el.dataset.state = "saved";
      el.textContent = "saved";
    } catch (e) {
      storageOK = false;
      document.getElementById("storage-banner").hidden = false;
    }
  }, 250);
}

/** Completed-item count for a dataset, without having to load its packet. */
function progressFor(dataset) {
  let raw = null;
  if (storageOK) {
    try { raw = localStorage.getItem(storeKey(dataset)); } catch (e) { raw = null; }
  }
  const saved = raw ? JSON.parse(raw) : memory[dataset.law_id];
  if (!saved || !saved.items) return { done: 0, flagged: 0 };
  let done = 0, flagged = 0;
  for (const record of Object.values(saved.items)) {
    const answers = record.answers || {};
    if (dataset.question_ids.every((q) => answers[q])) done += 1;
    if (dataset.question_ids.some((q) => answers[q] === YES)) flagged += 1;
  }
  return { done, flagged };
}

function recordFor(id) {
  if (!state.items[id]) state.items[id] = blank();
  return state.items[id];
}

const isComplete = (id) => {
  const record = state.items[id];
  return !!record && current.packet.questions.every((q) => record.answers[q.id]);
};
const isFlagged = (id) => {
  const record = state.items[id];
  return !!record && current.packet.questions.some((q) => record.answers[q.id] === YES);
};
const completedCount = () => current.packet.items.filter((it) => isComplete(it.id)).length;

/* ---------- dom helper ---------- */
function el(tag, attrs = {}, children = []) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") node.className = v;
    else if (k === "text") node.textContent = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else node.setAttribute(k, v);
  }
  for (const child of [].concat(children)) {
    if (child) node.appendChild(typeof child === "string" ? document.createTextNode(child) : child);
  }
  return node;
}

/** Split text into plain and evidence-marked runs, without touching innerHTML. */
function textWithEvidence(text, ranges) {
  const frag = document.createDocumentFragment();
  let cursor = 0;
  for (const [start, end] of ranges || []) {
    if (start > cursor) frag.appendChild(document.createTextNode(text.slice(cursor, start)));
    frag.appendChild(el("mark", { class: "evidence", text: text.slice(start, end) }));
    cursor = end;
  }
  if (cursor < text.length) frag.appendChild(document.createTextNode(text.slice(cursor)));
  return frag;
}

/* ---------- chrome ---------- */
function setChrome({ lawId, lawName, showTools, done, total }) {
  document.getElementById("law-id").textContent = lawId;
  document.getElementById("law-name").textContent = lawName || "";
  document.getElementById("gauge").hidden = !showTools;
  document.getElementById("savestate").hidden = !showTools;
  document.getElementById("download").hidden = !showTools;
  document.getElementById("import").hidden = !showTools;
  if (showTools) {
    document.getElementById("gauge-fill").style.width = `${total ? (done / total) * 100 : 0}%`;
    document.getElementById("gauge-count").textContent = `${done} of ${total} reviewed`;
  }
}

/* ---------- landing ---------- */
function renderLanding() {
  const app = document.getElementById("app");
  setChrome({ lawId: "Statutory QA review", lawName: "", showTools: false });
  document.title = "Statutory QA review";

  const wrap = el("div", { class: "landing stage" }, [
    el("span", { class: "eyebrow", text: "Expert validation" }),
    el("h1", { text: "Review generated questions against the statute" }),
    el("p", {
      class: "lede",
      text: "Each item shows a question, the answer we generated for it, and the exact provision "
        + "the answer is supposed to come from. You answer five checks about whether the item holds up.",
    }),
    el("p", {
      class: "lede",
      text: "Your work saves in this browser as you go, so you can stop and come back. "
        + "When you are done with a statute, use Download answers and send us the file.",
    }),
  ]);

  const sets = el("div", { class: "sets" });
  for (const dataset of manifest.datasets) {
    const { done, flagged } = progressFor(dataset);
    const pctDone = dataset.item_count ? (done / dataset.item_count) * 100 : 0;
    sets.appendChild(el("div", { class: "set" }, [
      el("div", { class: "who" }, [
        el("div", { class: "name" }, [el("span", { class: "id", text: dataset.law_id }), " " + dataset.full_name]),
        el("div", {
          class: "meta",
          text: `${dataset.item_count} items · ${dataset.release_point} release`
            + (flagged ? ` · ${flagged} flagged so far` : ""),
        }),
        el("div", { class: "progress" }, [
          el("div", { class: "track" }, [el("div", { class: "fill", style: `width:${pctDone}%` })]),
          el("span", { class: "count", text: `${done} of ${dataset.item_count}` }),
        ]),
      ]),
      el("div", { class: "go" }, [
        done > 0 && done < dataset.item_count
          ? el("button", { class: "btn primary", text: "Continue →", onclick: () => navigate(dataset.law_id) })
          : el("button", {
              class: done ? "btn" : "btn primary",
              text: done ? "Review again" : "Start →",
              onclick: () => navigate(dataset.law_id),
            }),
      ]),
    ]));
  }
  wrap.appendChild(sets);

  const anyProgress = manifest.datasets.some((d) => progressFor(d).done > 0);
  wrap.appendChild(el("p", { class: "footnote" }, [
    anyProgress
      ? el("button", { class: "btn", text: "Download everything answered so far", onclick: downloadAll })
      : "Nothing answered yet.",
  ]));

  app.replaceChildren(wrap);
}

/* ---------- source panel ---------- */
function citationChips(citation) {
  const wrap = el("div", { class: "citation-chips" });
  const match = citation.match(/^(.*?)((?:\([0-9A-Za-z]+\))*)$/);
  const base = match ? match[1].trim() : citation;
  const labels = match && match[2] ? match[2].match(/\([0-9A-Za-z]+\)/g) || [] : [];
  wrap.appendChild(el("span", { class: "chip base", text: base }));
  labels.forEach((label, i) => {
    wrap.appendChild(el("span", { class: "chip" + (i === labels.length - 1 ? " terminal" : ""), text: label }));
  });
  return wrap;
}

function renderProvision(item) {
  const wrap = el("div", { class: "ladder" });
  for (const seg of item.provision.segments) {
    const rung = el("div", { class: `rung ${seg.role === "primary" ? "primary" : "lead-in"}` });
    const label = seg.label || (seg.role === "primary" ? "cited provision" : "opening text");
    rung.appendChild(el("span", {
      class: "rung-label",
      text: seg.role === "primary" ? `${label} · cited provision` : `${label} · carried down`,
    }));
    const body = el("p");
    if (seg.heading) body.appendChild(el("span", { class: "rung-heading", text: seg.heading + " " }));
    body.appendChild(textWithEvidence(seg.text, seg.highlights));
    rung.appendChild(body);
    wrap.appendChild(rung);
  }
  wrap.appendChild(el("div", { class: "legend" }, [
    el("span", { class: "key" }, [el("span", { class: "swatch" }), "cited provision"]),
    el("span", { class: "key" }, [el("span", { class: "swatch grey" }), "text carried down from the parent subsection"]),
    el("span", { class: "key" }, [el("span", { class: "swatch wash" }), "quoted as the basis for the answer"]),
  ]));
  return wrap;
}

function renderSection(item) {
  const section = current.packet.sections[item.section_key];
  const wrap = el("div", { class: "section-view" });
  wrap.appendChild(el("h2", { class: "sec-title" }, [
    el("span", { class: "num", text: section.citation + " " }),
    section.heading || "",
  ]));
  for (const node of section.body) {
    if (!node.label && !node.text && !node.heading) continue;
    const cited = node.node_id === item.primary_node_id;
    const classes = ["node"];
    if (cited) classes.push("cited");
    if (node.status !== "operative") classes.push("non-operative");
    const p = el("p", {
      class: classes.join(" "),
      style: `margin-left:${Math.max(0, node.depth - 1) * 18}px`,
      id: cited ? "cited-node" : null,
    });
    if (node.label) p.appendChild(el("span", { class: "label", text: node.label }));
    if (node.heading) p.appendChild(el("span", { class: "heading", text: node.heading + " " }));
    p.appendChild(document.createTextNode(node.text));
    wrap.appendChild(p);
  }
  wrap.appendChild(el("div", { class: "links" }, [
    el("a", { href: item.links.house, target: "_blank", rel: "noopener", text: "Open on uscode.house.gov ↗" }),
    el("a", { href: item.links.cornell, target: "_blank", rel: "noopener", text: "Open on Cornell LII ↗" }),
  ]));
  return wrap;
}

/* ---------- review ---------- */
let lastPainted = { itemId: null, tab: null, scrollTop: 0 };
let pendingCitedScroll = false;
let activeQuestion = null;
let itemEnteredAt = Date.now();

function renderReview() {
  const app = document.getElementById("app");
  const packet = current.packet;
  const done = completedCount();
  setChrome({
    lawId: packet.law_id, lawName: packet.law_full_name,
    showTools: true, done, total: packet.items.length,
  });
  document.title = `${packet.law_id} review`;

  if (state.index >= packet.items.length) {
    app.replaceChildren(renderDone());
    return;
  }

  const item = packet.items[state.index];
  const record = recordFor(item.id);
  const deck = el("div", { class: "deck stage" });

  /* source column */
  const source = el("div", { class: "column source" });
  const head = el("div", { class: "source-head" }, [
    el("span", { class: "eyebrow", text: "Source of record" }),
    citationChips(item.citation),
  ]);
  const tabs = el("div", { class: "tabs", role: "tablist" });
  const body = el("div", { class: "source-body" });

  // Answering re-renders the page; keep her place in the statute when only the
  // answers changed, but jump to the cited provision when the item or tab does.
  const paint = () => {
    const keep = lastPainted.itemId === item.id && lastPainted.tab === state.sourceTab;
    const keepAt = lastPainted.scrollTop;
    body.replaceChildren(state.sourceTab === "provision" ? renderProvision(item) : renderSection(item));
    if (keep) {
      body.scrollTop = keepAt;
    } else {
      body.scrollTop = 0;
      pendingCitedScroll = state.sourceTab === "section";
    }
    lastPainted = { itemId: item.id, tab: state.sourceTab, scrollTop: body.scrollTop };
  };
  body.addEventListener("scroll", () => { lastPainted.scrollTop = body.scrollTop; }, { passive: true });

  for (const [key, label] of [["provision", "Cited provision"], ["section", "Full section"]]) {
    tabs.appendChild(el("button", {
      class: "tab", role: "tab", "aria-selected": String(state.sourceTab === key), text: label,
      onclick: () => {
        state.sourceTab = key;
        [...tabs.children].forEach((tab, i) => tab.setAttribute("aria-selected", String(i === (key === "provision" ? 0 : 1))));
        paint();
        if (pendingCitedScroll) {
          pendingCitedScroll = false;
          const cited = document.getElementById("cited-node");
          if (cited) cited.scrollIntoView({ block: "center", behavior: "auto" });
        }
        save();
      },
    }));
  }
  head.appendChild(tabs);
  source.append(head, body);
  paint();

  /* review column */
  const assay = el("div", { class: "column assay" });
  assay.appendChild(el("div", { class: "assay-head" }, [
    el("span", { class: "eyebrow", text: `Item ${state.index + 1} of ${packet.items.length}` }),
    el("span", { class: "item-id", text: item.id }),
  ]));
  assay.appendChild(el("div", { class: "pair" }, [
    el("span", { class: "eyebrow", text: "Question" }),
    el("p", { class: "q", text: item.question }),
    el("div", { class: "a-wrap" }, [
      el("span", { class: "kind", text: item.answer_type === "yes_no" ? "Answer · yes/no" : "Answer · short" }),
      el("p", { class: "a", text: item.answer }),
    ]),
  ]));
  assay.appendChild(el("div", { class: "probe-intro" }, [
    el("span", { class: "eyebrow", text: "Five checks" }),
    el("span", { class: "hint", text: "Yes flags a problem. No means the item is fine on that check." }),
  ]));

  packet.questions.forEach((question, qi) => {
    const probe = el("div", {
      class: "probe" + (record.answers[question.id] ? " answered" : "")
        + (record.answers[question.id] === YES ? " flagged" : ""),
      id: `probe-${question.id}`,
    });
    probe.appendChild(el("div", { class: "probe-title" }, [
      el("span", { class: "tag", text: question.id }),
      el("span", { class: "name", text: question.title }),
    ]));
    probe.appendChild(el("p", { class: "probe-text", text: question.text }));

    const choices = el("div", { class: "choices", role: "group", "aria-label": question.title });
    for (const choice of CHOICES) {
      choices.appendChild(el("button", {
        class: `choice ${choice.cls}`,
        "aria-pressed": String(record.answers[question.id] === choice.value),
        onclick: () => setAnswer(item.id, question.id, choice.value, qi),
      }, [choice.label, el("span", { class: "key", text: choice.key })]));
    }
    probe.appendChild(choices);

    const note = el("div", { class: "probe-note" }, [
      el("textarea", {
        placeholder: "What is the problem? (optional)",
        oninput: (ev) => { recordFor(item.id).notes[question.id] = ev.target.value; markSaving(); save(); },
      }),
    ]);
    note.firstChild.value = record.notes[question.id] || "";
    probe.appendChild(note);
    assay.appendChild(probe);
  });

  const comment = el("div", { class: "closing" }, [
    el("label", { class: "eyebrow", for: "comment", text: "Anything else about this item" }),
    el("textarea", {
      id: "comment", placeholder: "Optional",
      oninput: (ev) => { recordFor(item.id).comment = ev.target.value; markSaving(); save(); },
    }),
  ]);
  comment.querySelector("textarea").value = record.comment || "";
  assay.appendChild(comment);

  const complete = isComplete(item.id);
  const answered = packet.questions.filter((q) => record.answers[q.id]).length;
  assay.appendChild(el("div", { class: "nav" }, [
    el("button", { class: "btn ghost", text: "← Previous", disabled: state.index === 0, onclick: () => go(state.index - 1) }),
    el("span", {
      class: "status" + (complete ? " ready" : ""),
      text: complete ? "All five answered" : `${answered} of ${packet.questions.length} answered`,
    }),
    el("button", {
      class: "btn primary",
      text: state.index === packet.items.length - 1 ? "Finish →" : "Next item →",
      onclick: () => go(state.index + 1),
    }),
  ]));

  const keys = el("div", { class: "shortcuts" });
  for (const [combo, what] of [["y / n / u", "answer"], ["1–5", "jump to a check"], ["← / →", "move between items"], ["f", "full section text"]]) {
    keys.appendChild(el("span", {}, [el("b", { text: combo }), " " + what]));
  }
  assay.appendChild(keys);

  const indexPanel = el("div", { class: "index", id: "index-panel" });
  const dots = el("div", { class: "dots" });
  packet.items.forEach((entry, i) => {
    const classes = ["dot"];
    if (isComplete(entry.id)) classes.push("done");
    if (isFlagged(entry.id)) classes.push("flagged");
    if (i === state.index) classes.push("current");
    dots.appendChild(el("button", {
      class: classes.join(" "), text: String(i + 1),
      title: `Item ${i + 1}${isComplete(entry.id) ? " · reviewed" : ""}${isFlagged(entry.id) ? " · flagged" : ""}`,
      onclick: () => go(i),
    }));
  });
  indexPanel.append(
    el("p", { class: "hint", text: "Outlined in red means you flagged at least one problem." }),
    dots,
  );
  assay.appendChild(el("button", {
    class: "btn ghost index-toggle", text: "All items",
    onclick: () => document.getElementById("index-panel").classList.toggle("open"),
  }));
  assay.appendChild(indexPanel);

  deck.append(source, assay);
  app.replaceChildren(deck);

  if (pendingCitedScroll) {
    pendingCitedScroll = false;
    const cited = document.getElementById("cited-node");
    if (cited) {
      cited.scrollIntoView({ block: "center", behavior: "auto" });
      lastPainted.scrollTop = body.scrollTop;
    }
  }
}

function renderDone() {
  const packet = current.packet;
  const done = completedCount();
  const unfinished = packet.items.map((it, i) => [it, i]).filter(([it]) => !isComplete(it.id));
  const wrap = el("div", { class: "done stage" }, [
    el("span", { class: "eyebrow", text: `End of ${packet.law_id}` }),
    el("h2", { text: done === packet.items.length ? "Review complete" : "Almost there" }),
    el("p", {
      text: done === packet.items.length
        ? `You reviewed all ${packet.items.length} items. Download the answers file and send it back — nothing leaves this page until you do.`
        : `${done} of ${packet.items.length} items are fully answered. You can download what you have now and pick up the rest later in this browser.`,
    }),
  ]);
  if (unfinished.length) {
    const list = el("div", { class: "dots", style: "margin-top:16px" });
    unfinished.forEach(([, i]) => list.appendChild(el("button", { class: "dot", text: String(i + 1), onclick: () => go(i) })));
    wrap.append(el("p", { class: "eyebrow", text: "Still open" }), list);
  }
  wrap.appendChild(el("div", { class: "actions" }, [
    el("button", { class: "btn primary", text: "Download answers", onclick: download }),
    el("button", { class: "btn ghost", text: "← Back to the last item", onclick: () => go(packet.items.length - 1) }),
    el("button", { class: "btn ghost", text: "All statutes", onclick: () => navigate(null) }),
  ]));
  return wrap;
}

function setAnswer(itemId, questionId, value, questionIndex) {
  const record = recordFor(itemId);
  record.answers[questionId] = value;
  record.updated_at = new Date().toISOString();
  markSaving();
  save();
  renderReview();
  const next = current.packet.questions.slice(questionIndex + 1).find((q) => !record.answers[q.id]);
  activeQuestion = next ? next.id : questionId;
  const target = document.getElementById(`probe-${activeQuestion}`);
  if (target) target.scrollIntoView({ block: "center", behavior: "smooth" });
}

function go(index) {
  const packet = current.packet;
  const record = recordFor(packet.items[Math.min(state.index, packet.items.length - 1)].id);
  record.seconds = (record.seconds || 0) + Math.round((Date.now() - itemEnteredAt) / 1000);
  itemEnteredAt = Date.now();
  state.index = Math.max(0, Math.min(index, packet.items.length));
  activeQuestion = null;
  save();
  const suffix = state.index < packet.items.length ? `/${state.index + 1}` : "";
  history.replaceState(null, "", `#/${packet.law_id}${suffix}`);
  renderReview();
  window.scrollTo({ top: 0, behavior: "auto" });
}

/* ---------- export ---------- */
function payloadFor(dataset, packet, saved) {
  return {
    law_id: packet.law_id,
    packet_sha256: packet.packet_sha256,
    release_point: packet.release_point,
    started_at: saved.started_at || null,
    exported_at: new Date().toISOString(),
    schema: "annotator-responses/1",
    responses: packet.items.map((item, i) => {
      const record = (saved.items || {})[item.id] || blank();
      const answers = record.answers || {};
      return {
        id: item.id,
        display_position: i + 1,
        citation: item.citation,
        answers,
        notes: record.notes || {},
        comment: record.comment || "",
        seconds_on_item: record.seconds || 0,
        complete: packet.questions.every((q) => answers[q.id]),
      };
    }),
  };
}

function saveFile(name, data) {
  const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
  const url = URL.createObjectURL(blob);
  const a = el("a", { href: url, download: name });
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

const stamp = () => new Date().toISOString().slice(0, 10);

function download() {
  if (!current) return;
  saveFile(
    `responses_${current.packet.law_id.toLowerCase()}_${stamp()}.json`,
    payloadFor(current.dataset, current.packet, state),
  );
}

async function downloadAll() {
  const bundles = [];
  for (const dataset of manifest.datasets) {
    if (progressFor(dataset).done === 0 && progressFor(dataset).flagged === 0) continue;
    const packet = await loadPacket(dataset);
    bundles.push(payloadFor(dataset, packet, loadState(dataset)));
  }
  if (!bundles.length) return;
  saveFile(`responses_all_${stamp()}.json`, { schema: "annotator-responses-bundle/1", exported_at: new Date().toISOString(), bundles });
}

/* ---------- routing and boot ---------- */
async function loadPacket(dataset) {
  if (!packets[dataset.law_id]) {
    const response = await fetch(dataset.file, { cache: "no-cache" });
    if (!response.ok) throw new Error(`${dataset.file}: ${response.status}`);
    packets[dataset.law_id] = await response.json();
  }
  return packets[dataset.law_id];
}

function navigate(lawId, position) {
  const suffix = lawId ? `#/${lawId}${position ? `/${position}` : ""}` : "#/";
  if (location.hash === suffix) route();
  else location.hash = suffix;
}

function notice(title, body) {
  document.getElementById("app").replaceChildren(el("div", { class: "notice stage" }, [
    el("span", { class: "eyebrow", text: "Nothing to review" }),
    el("h2", { text: title }),
    el("p", { text: body }),
    el("p", {}, [el("button", { class: "btn ghost", text: "← All statutes", onclick: () => navigate(null) })]),
  ]));
}

async function route() {
  const parts = (location.hash || "#/").replace(/^#\/?/, "").split("/").filter(Boolean);
  const lawId = parts[0];
  if (!lawId) {
    current = null;
    state = null;
    renderLanding();
    window.scrollTo({ top: 0, behavior: "auto" });
    return;
  }
  const dataset = manifest.datasets.find((d) => d.law_id.toLowerCase() === lawId.toLowerCase());
  if (!dataset) {
    setChrome({ lawId: "Statutory QA review", lawName: "", showTools: false });
    notice(`No packet for “${lawId}”`, "That statute is not in this review site yet. Pick one from the list.");
    return;
  }
  try {
    const packet = await loadPacket(dataset);
    current = { dataset, packet };
    state = loadState(dataset);
    const requested = Number(parts[1]);
    if (Number.isFinite(requested) && requested >= 1 && requested <= packet.items.length) {
      state.index = requested - 1;
    }
    itemEnteredAt = Date.now();
    lastPainted = { itemId: null, tab: null, scrollTop: 0 };
    renderReview();
  } catch (e) {
    setChrome({ lawId: "Statutory QA review", lawName: "", showTools: false });
    notice("That packet could not be loaded", `${e.message}. Reload the page, and tell us if it keeps happening.`);
  }
}

document.getElementById("home").addEventListener("click", () => navigate(null));
document.getElementById("download").addEventListener("click", download);
document.getElementById("import").addEventListener("click", () => document.getElementById("file-input").click());
document.getElementById("file-input").addEventListener("change", (ev) => {
  const file = ev.target.files[0];
  if (!file) return;
  const reader = new FileReader();
  reader.onload = () => {
    try {
      const data = JSON.parse(reader.result);
      const bundles = data.bundles || [data];
      let loaded = 0;
      for (const bundle of bundles) {
        if (!current || bundle.packet_sha256 !== current.packet.packet_sha256) continue;
        for (const response of bundle.responses || []) {
          const record = recordFor(response.id);
          record.answers = response.answers || {};
          record.notes = response.notes || {};
          record.comment = response.comment || "";
          record.seconds = response.seconds_on_item || 0;
        }
        loaded += 1;
      }
      if (!loaded) {
        alert(`That file has no answers for ${current ? current.packet.law_id : "this packet"}, so nothing was loaded.`);
        return;
      }
      save();
      renderReview();
    } catch (e) {
      alert("That file could not be read as answers.");
    }
  };
  reader.readAsText(file);
  ev.target.value = "";
});

const themeBtn = document.getElementById("theme");
const currentTheme = () =>
  document.documentElement.getAttribute("data-theme")
  || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
const labelTheme = () => { themeBtn.textContent = currentTheme() === "dark" ? "Light" : "Dark"; };
themeBtn.addEventListener("click", () => {
  const next = currentTheme() === "dark" ? "light" : "dark";
  document.documentElement.setAttribute("data-theme", next);
  labelTheme();
  try { localStorage.setItem("statute-qa-review::theme", next); } catch (e) {}
});
try {
  const saved = localStorage.getItem("statute-qa-review::theme");
  if (saved) document.documentElement.setAttribute("data-theme", saved);
} catch (e) {}
labelTheme();

document.addEventListener("keydown", (ev) => {
  if (ev.metaKey || ev.ctrlKey || ev.altKey) return;
  const tag = document.activeElement && document.activeElement.tagName;
  if (tag === "TEXTAREA" || tag === "INPUT") return;
  if (!current || !state || state.index >= current.packet.items.length) return;

  const packet = current.packet;
  const item = packet.items[state.index];
  const record = recordFor(item.id);
  const key = ev.key.toLowerCase();

  if (key === "arrowright") { ev.preventDefault(); return go(state.index + 1); }
  if (key === "arrowleft") { ev.preventDefault(); return go(state.index - 1); }
  if (key === "f") {
    ev.preventDefault();
    state.sourceTab = state.sourceTab === "provision" ? "section" : "provision";
    save();
    return renderReview();
  }
  if (/^[1-9]$/.test(key)) {
    const question = packet.questions[Number(key) - 1];
    if (!question) return;
    ev.preventDefault();
    activeQuestion = question.id;
    document.getElementById(`probe-${question.id}`).scrollIntoView({ block: "center", behavior: "smooth" });
    return;
  }
  const choice = CHOICES.find((c) => c.key === key);
  if (choice) {
    const target = activeQuestion || (packet.questions.find((q) => !record.answers[q.id]) || {}).id;
    if (!target) return;
    ev.preventDefault();
    setAnswer(item.id, target, choice.value, packet.questions.findIndex((q) => q.id === target));
  }
});

window.addEventListener("hashchange", route);
window.addEventListener("beforeunload", (ev) => {
  if (!storageOK && current && completedCount() > 0) { ev.preventDefault(); ev.returnValue = ""; }
});

(async function boot() {
  try {
    const response = await fetch("data/manifest.json", { cache: "no-cache" });
    if (!response.ok) throw new Error(`manifest: ${response.status}`);
    manifest = await response.json();
  } catch (e) {
    notice(
      "The review data could not be loaded",
      "This page needs to be opened over a web address rather than as a local file. "
        + "If you are running it yourself, serve the folder with: python -m http.server",
    );
    return;
  }
  route();
})();
