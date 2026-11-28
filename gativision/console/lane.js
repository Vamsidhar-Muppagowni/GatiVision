const el = (id) => document.getElementById(id);
const money = new Intl.NumberFormat("en-IN", {
  style: "currency",
  currency: "INR",
});
const inr = (paise) => money.format(paise / 100);
const clock = new Intl.DateTimeFormat("en-GB", {
  timeZone: "Asia/Kolkata",
  timeStyle: "medium",
});
const date = new Intl.DateTimeFormat("en-IN", {
  timeZone: "Asia/Kolkata",
  dateStyle: "medium",
});
const timeOf = (at) => clock.format(at * 1000);
const kinds = {
  toll: "Toll crossing",
  parking_entry: "Parking entry",
  parking_exit: "Parking exit",
};
const decisions = {
  posted: "Posted",
  review: "Needs review",
  dismissed: "Dismissed",
};
const states = {
  idle: "Standby",
  starting: "Connecting",
  running: "Running",
  stopping: "Stopping",
  stopped: "Stopped",
  ended: "Recording ended",
  error: "Feed error",
  stalled: "Feed stalled",
};

let scans = [];
let filter = "all";
let reviewRow;
let accountRow;
let account;
let payment;
let uploadKey;
let commandBusy = false;
let streamSession = null;

function message(id, text = "") {
  el(id).textContent = text;
  el(id).hidden = !text;
}

async function api(path, options) {
  const response = await fetch(path, { cache: "no-store", ...options });
  if (!response.ok) {
    const data = await response.json().catch(() => ({}));
    const detail =
      typeof data.detail === "string"
        ? data.detail
        : "Check the submitted details.";
    throw new Error(detail + " (" + response.status + ")");
  }
  return response.json();
}

const postJSON = (path, data) =>
  api(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });

function badge(node, status, text) {
  node.className = "pill " + status;
  node.textContent = text;
}

function renderLane(lane) {
  const active = ["running", "starting", "stopping"].includes(lane.state);
  const state = lane.stalled ? "stalled" : lane.state;
  badge(el("state"), state, states[state]);
  el("frames").textContent = lane.frames;
  el("crossings").textContent = lane.passages;
  el("start").disabled = active || commandBusy;
  el("stop").disabled = !active || commandBusy || lane.state === "stopping";
  el("source").disabled = active || commandBusy;
  el("source").options[1].disabled = !lane.configured;
  if (active) el("source").value = lane.source;
  if (lane.error) message("capture-error", lane.error);
  const available = active || lane.frames > 0;
  if (available && streamSession !== lane.session_id) {
    streamSession = lane.session_id;
    el("preview").src =
      "/lane/preview?session=" +
      encodeURIComponent(streamSession) +
      "&t=" +
      Date.now();
  }
  el("poster").hidden = available;
  el("preview").hidden = !available;
  const origin = lane.source === "demo" ? "Demo recording" : "Configured feed";
  el("caption").textContent = available
    ? origin + " · " + states[state]
    : "Standby illustration";
}

el("preview").onerror = () => {
  streamSession = null;
  message(
    "capture-error",
    "Camera preview unavailable. Reconnecting to the feed…",
  );
};
el("preview").onload = () => {
  if (el("capture-error").textContent.startsWith("Camera preview unavailable"))
    message("capture-error");
};

async function command(path) {
  if (commandBusy) return;
  commandBusy = true;
  el("start").disabled = el("stop").disabled = true;
  message("capture-error");
  try {
    await api(path, { method: "POST" });
  } catch (error) {
    message("capture-error", error.message);
  } finally {
    commandBusy = false;
  }
}
el("start").onclick = () => command("/lane/start?source=" + el("source").value);
el("stop").onclick = () => command("/lane/stop");

function action(row, long = false) {
  const button = document.createElement("button");
  if (row.status === "review") {
    button.textContent = long ? "Review passage" : "Review";
    button.onclick = () => openReview(row);
  } else if (row.plate && row.status === "posted") {
    button.textContent = long ? "View vehicle account" : "Account";
    button.onclick = () => openAccount(row);
  } else {
    return document.createTextNode("—");
  }
  return button;
}

function renderLatest(row) {
  el("waiting").hidden = !!row;
  el("latest-data").hidden = !row;
  if (!row) return;
  badge(el("latest-status"), row.status, decisions[row.status]);
  el("latest-plate").textContent = row.plate || "Unconfirmed";
  el("latest-time").textContent =
    date.format(row.at * 1000) + " · " + timeOf(row.at) + " IST";
  el("latest-kind").textContent = kinds[row.kind];
  el("latest-amount").textContent = inr(row.amount_paise);
  el("latest-candidate").textContent = row.candidate || "Unreadable";
  el("latest-score").textContent = row.candidate
    ? (row.score * 100).toFixed(1) + "%"
    : "—";
  message("latest-reason", row.status === "review" ? row.reason : "");
  el("latest-action").replaceChildren(action(row, true));
}

for (const [key, label] of Object.entries({
  all: "All events",
  ...decisions,
})) {
  const button = document.createElement("button");
  button.dataset.filter = key;
  button.textContent = label;
  button.onclick = () => {
    filter = key;
    renderLedger();
  };
  el("filters").append(button);
}

function renderLedger() {
  el("filters")
    .querySelectorAll("button")
    .forEach((button) => {
      button.setAttribute(
        "aria-pressed",
        String(button.dataset.filter === filter),
      );
    });
  const rows = document.createDocumentFragment();
  for (const row of scans.filter(
    (row) => filter === "all" || row.status === filter,
  )) {
    const tr = document.createElement("tr");
    tr.insertCell().textContent = timeOf(row.at);
    tr.cells[0].title = date.format(row.at * 1000);
    tr.insertCell().textContent = row.plate || row.candidate || "Unreadable";
    tr.insertCell().textContent = kinds[row.kind];
    const pill = document.createElement("span");
    badge(pill, row.status, decisions[row.status]);
    tr.insertCell().append(pill);
    tr.insertCell().textContent = inr(row.amount_paise);
    tr.insertCell().append(action(row));
    rows.append(tr);
  }
  if (!rows.childElementCount) {
    const row = document.createElement("tr");
    const cell = row.insertCell();
    cell.colSpan = 6;
    cell.textContent = "No passages in this view.";
    rows.append(row);
  }
  el("rows").replaceChildren(rows);
}

function openReview(row) {
  reviewRow = row;
  el("evidence").src = "/scans/" + row.id + "/image";
  el("evidence-caption").textContent =
    "Retained evidence · " + timeOf(row.at) + " IST";
  el("review-candidate").textContent = row.candidate || "Unreadable";
  el("review-reason").textContent = row.reason;
  el("plate").value = row.candidate || "";
  el("note").value = "";
  message("review-error");
  el("review").showModal();
}
el("evidence").onerror = () => {
  el("evidence-caption").textContent =
    "Evidence unavailable. Recheck the passage status.";
};

function lockForm(form, locked) {
  for (const item of form.elements) item.disabled = locked;
}

el("decision").onsubmit = async (event) => {
  event.preventDefault();
  const plate =
    event.submitter.value === "dismiss"
      ? null
      : el("plate").value.trim().toUpperCase();
  if (plate === "")
    return message("review-error", "Enter a verified registration.");
  const form = event.currentTarget;
  const note = el("note").value.trim();
  if (!note) return message("review-error", "Enter an operator note.");
  lockForm(form, true);
  try {
    const row = await postJSON("/scans/" + reviewRow.id + "/review", {
      plate,
      note,
    });
    el("announce").textContent =
      "Passage " + decisions[row.status] + ", " + inr(row.amount_paise);
    el("review").close();
  } catch (error) {
    message("review-error", error.message);
  } finally {
    lockForm(form, false);
  }
};

async function loadAccount(row) {
  const data = await api("/vehicles/" + encodeURIComponent(row.plate));
  if (accountRow !== row || !el("account").open) return;
  account = data;
  el("class").textContent = data.class;
  el("dues").textContent = inr(data.passage_dues_paise);
  el("total").textContent = inr(data.total_dues_paise);
  el("challans").replaceChildren(
    ...data.challans.map((challan) => {
      const li = document.createElement("li");
      li.textContent =
        challan.reason + " · " + challan.id + " · " + inr(challan.amount_paise);
      return li;
    }),
  );
  if (!data.challans.length) el("challans").textContent = "None outstanding";
  el("settle").disabled = !data.passage_dues_paise;
}

async function openAccount(row) {
  accountRow = row;
  account = payment = null;
  el("registration").textContent = row.plate;
  el("this-fee").textContent = inr(row.amount_paise);
  for (const id of ["class", "dues", "total", "challans"])
    el(id).textContent = "Loading…";
  el("payment-confirm").hidden = true;
  el("settle").disabled = true;
  el("settle").hidden = false;
  message("receipt");
  message("account-error");
  el("account").showModal();
  try {
    await loadAccount(row);
  } catch (error) {
    message("account-error", error.message);
  }
}

el("settle").onclick = () => {
  payment = { key: crypto.randomUUID(), amount: account.passage_dues_paise };
  el("quote").textContent =
    "Settle " +
    inr(payment.amount) +
    " in passage fees for " +
    account.plate +
    "?";
  el("payment-confirm").hidden = false;
  el("settle").hidden = true;
};
el("cancel-payment").onclick = () => {
  el("payment-confirm").hidden = true;
  el("settle").hidden = false;
};
el("pay").onclick = async () => {
  const row = accountRow;
  const request = payment;
  el("pay").disabled = el("cancel-payment").disabled = true;
  message("account-error");
  try {
    const receipt = await postJSON("/simulated-payments/" + request.key, {
      plate: row.plate,
      amount_paise: request.amount,
    });
    if (row !== accountRow) return;
    message(
      "receipt",
      "Simulated receipt " + receipt.id + " · " + inr(receipt.amount_paise),
    );
    el("cancel-payment").onclick();
    el("settle").disabled = true;
    await loadAccount(row);
  } catch (error) {
    if (row === accountRow) {
      message("account-error", error.message);
      if (error.message.endsWith("(409)")) {
        el("cancel-payment").onclick();
        await loadAccount(row).catch((e) =>
          message("account-error", e.message),
        );
      }
    }
  } finally {
    el("pay").disabled = el("cancel-payment").disabled = false;
  }
};

el("manual-open").onclick = () => {
  el("upload").reset();
  uploadKey = crypto.randomUUID();
  message("upload-error");
  el("manual").showModal();
};
el("upload").onchange = () => {
  uploadKey = crypto.randomUUID();
};
el("upload").onsubmit = async (event) => {
  event.preventDefault();
  const file = el("file").files[0];
  if (file.size > 2_000_000)
    return message("upload-error", "Choose an image smaller than 2 MB.");
  const form = event.currentTarget;
  const query = new URLSearchParams({
    kind: el("event").value,
    source: el("image-type").value,
  });
  lockForm(form, true);
  try {
    const row = await api("/scans/" + uploadKey + "?" + query, {
      method: "POST",
      body: file,
    });
    filter = "all";
    el("announce").textContent = "Scan " + decisions[row.status];
    el("manual").close();
  } catch (error) {
    message("upload-error", error.message);
  } finally {
    lockForm(form, false);
  }
};

document.querySelectorAll("[data-close]").forEach((button) => {
  button.onclick = () => button.closest("dialog").close();
});

let signature = null;
async function poll() {
  try {
    const [lane, rows] = await Promise.all([
      api("/lane"),
      api("/scans?limit=200"),
    ]);
    el("manual-open").disabled = false;
    el("offline").hidden = true;
    renderLane(lane);
    const next = JSON.stringify(rows);
    if (signature !== next) {
      if (signature !== null && rows.length)
        el("announce").textContent =
          (rows[0].plate || "Unconfirmed passage") +
          " · " +
          decisions[rows[0].status];
      signature = next;
      scans = rows;
      renderLatest(rows[0]);
      renderLedger();
    }
  } catch {
    el("manual-open").disabled = true;
    streamSession = null;
    el("offline").hidden = false;
    el("start").disabled = el("stop").disabled = true;
    badge(el("state"), "error", "Disconnected");
    el("caption").textContent = "Disconnected · feed unavailable";
  }
  setTimeout(poll, 800);
}
el("clock").textContent = clock.format(Date.now()) + " IST";
setInterval(() => {
  el("clock").textContent = clock.format(Date.now()) + " IST";
}, 1000);
poll();
