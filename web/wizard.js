
const byId = (id) => document.getElementById(id);
const sections = [...document.querySelectorAll(".card section")];
const steps = [...byId("steps").children];
const token = document.querySelector('meta[name="session"]').content;
const target = () => byId("target").value;
const labels = ["開始", "確認して進む", "確認して進む", "出力する", "選択を確認", "取込を実行", "照合を実行"];
const integer = new Intl.NumberFormat("ja-JP");
let step = 0;
let targetReady = false;
let returnToReview = false;
let busy = false;
let payrollPackage;
let receipt;
let sourceOptions = [];

for (const [name, value, database] of [
  ["source", "v7-postgres", "updsv7"],
  ["target", "phr-postgres", "ohr"]
]) {
  const panel = byId(name + "Connection");
  panel.append(byId("connectionFields").content.cloneNode(true));
  panel.querySelector('[name="dbname"]').value = database;
  byId(name).addEventListener("change", () => {
    panel.hidden = byId(name).value !== value;
    if (name === "target") targetReady = false;
  });
}

function connection(name) {
  return Object.fromEntries([...byId(name + "Connection").querySelectorAll("input,select")]
    .map((field) => [field.name, field.value]));
}

function setOptions(control, rows, label) {
  control.replaceChildren(...rows.map((row, index) => new Option(label(row), row.id ?? index)));
}

function fillMonths() {
  const option = sourceOptions[Number(byId("sourceOptions").value)];
  if (option) {
    byId("first").value = option.first;
    byId("last").value = option.last;
  }
}

byId("sourceOptions").addEventListener("change", fillMonths);

async function request(action, data = {}) {
  const reply = await fetch(action, {
    method: "POST",
    headers: {"Content-Type": "application/json", "X-Session": token},
    body: JSON.stringify(data)
  });
  const result = await reply.json();
  if (!reply.ok) throw new Error(result.error);
  return result;
}

function status(message = "", error = false) {
  byId("status").textContent = message;
  byId("status").classList.toggle("error", error);
}

function showStep(index) {
  step = index;
  sections.forEach((section, n) => { section.hidden = n !== step; });
  steps.forEach((item, n) => {
    if (n === step) item.setAttribute("aria-current", "step");
    else item.removeAttribute("aria-current");
  });
  byId("back").hidden = step === 0;
  byId("skip").hidden = step !== 2;
  byId("loadSaved").hidden = step !== 0;
  byId("next").textContent = labels[step];
  sections[step].querySelector("h2").focus();
  status();
}

function selectedMonths() {
  return [...byId("review").querySelectorAll("input:checked")].map((input) => input.value);
}

function renderTable(parent, summary, selectable = false) {
  parent.replaceChildren();
  if (!summary.length) return;
  const table = document.createElement("table");
  const header = table.createTHead().insertRow();
  const body = table.createTBody();
  for (const title of selectable ? ["取込", "給与年月", "明細件数", "金額合計"] : ["給与年月", "明細件数", "金額合計"]) {
    const cell = document.createElement("th");
    cell.scope = "col";
    cell.textContent = title;
    header.append(cell);
  }
  for (const row of summary) {
    const line = body.insertRow();
    if (selectable) {
      const checkbox = document.createElement("input");
      checkbox.type = "checkbox";
      checkbox.value = row.month;
      checkbox.setAttribute("aria-label", row.month + " を取り込む");
      line.insertCell().append(checkbox);
    }
    line.insertCell().textContent = row.month;
    line.insertCell().textContent = integer.format(row.count) + "件";
    line.insertCell().textContent = integer.format(row.total) + "円";
  }
  parent.append(table);
}

async function inspect(file) {
  const inspection = await request("/inspect", {package: file});
  payrollPackage = file;
  renderTable(byId("review"), inspection.months, true);
}

async function perform(action) {
  if (busy) return;
  busy = true;
  const controls = [...document.querySelectorAll("button,input,select")].filter((item) => !item.disabled);
  controls.forEach((item) => { item.disabled = true; });
  status("処理中です。しばらくお待ちください。");
  try {
    await action();
  } catch (error) {
    status(error instanceof TypeError ? "ツールとの接続を確認してください。" : error.message, true);
  } finally {
    busy = false;
    controls.forEach((item) => { item.disabled = false; });
  }
}

const advance = [
  () => showStep(1),
  async () => {
    const result = await request("/config/source", {source: byId("source").value, connection: connection("source")});
    if (!result.ready) throw new Error("V7 の出力元を選択してください。");
    sourceOptions = result.options ?? [];
    byId("mode").hidden = byId("source").value !== "v7-sample";
    byId("sourceScope").hidden = !sourceOptions.length;
    setOptions(byId("sourceOptions"), sourceOptions, (row) => row.company + " ／ " + row.system);
    if (sourceOptions.length) fillMonths();
    else {
      byId("first").value = "2026-01";
      byId("last").value = "2026-03";
    }
    showStep(2);
  },
  async () => {
    const result = await request("/config/target", {target: target(), connection: connection("target")});
    targetReady = result.ready;
    if (!targetReady) throw new Error("PHR の取込先を選択してください。");
    setOptions(byId("patterns"), result.patterns ?? [], (row) => row.label);
    showStep(returnToReview ? 4 : 3);
    returnToReview = false;
  },
  async () => {
    const option = sourceOptions[Number(byId("sourceOptions").value)];
    const kinds = [...document.querySelectorAll('[name="kind"]:checked')].map((field) => Number(field.value));
    const result = await request("/export", {first: byId("first").value, last: byId("last").value,
      company: option?.company, system: option?.system, kinds});
    await inspect(result);
    byId("download").hidden = false;
    byId("downloadReview").hidden = false;
    if (result.format === 1) savePackage();
    showStep(4);
    status("出力パッケージを作成しました。");
  },
  () => {
    if (!selectedMonths().length) throw new Error("取り込む給与年月を選択してください。");
    if (!targetReady || (payrollPackage.format === 2) !== (target() === "phr-postgres")) {
      returnToReview = true;
      showStep(2);
      status("取り込む前に PHR の取込先を設定してください。");
      return;
    }
    const actual = payrollPackage.format === 2;
    const config = connection("target");
    byId("importSettings").hidden = !actual;
    byId("selection").textContent = (actual ? config.host + ":" + config.port + " / " + config.dbname
      : "PHR サンプル環境") + " ／ " + selectedMonths().join("、");
    showStep(5);
  },
  async () => {
    receipt = {target: target(), package: payrollPackage, months: selectedMonths(),
      pattern: byId("patterns").value, openDate: byId("openDate").value,
      openTime: byId("openTime").value, dryRun: byId("dryRun").checked};
    const result = await request("/import", receipt);
    showStep(6);
    byId("verification").textContent =
      (result.dryRun ? "仮取込 " : "取込 ") + result.inserted + "件 ／ 登録済み " + result.existing + "件";
  },
  async () => {
    const result = await request("/verify", receipt);
    renderTable(byId("verification"), result.actual);
    status(result.matched ? (receipt.package.format === 2 && receipt.dryRun ? "仮取込の全明細が一致しました。" : "選択した全明細が一致しました。") : "取込先の明細に差異があります。", !result.matched);
  }
];

function savePackage() {
  const url = URL.createObjectURL(new Blob([JSON.stringify(payrollPackage)], {type: "application/json"}));
  const link = document.createElement("a");
  link.href = url;
  link.download = (payrollPackage.format === 2 ? "v7-" : "v7-sample-") + payrollPackage.months[0] + ".payroll.json";
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

byId("download").addEventListener("click", savePackage);
byId("downloadReview").addEventListener("click", savePackage);
byId("loadSaved").addEventListener("click", () => showStep(4));
byId("next").addEventListener("click", () => perform(advance[step]));
byId("back").addEventListener("click", () => {
  showStep(returnToReview && step === 2 ? 4 : step - 1);
  returnToReview = false;
});
byId("skip").addEventListener("click", () => perform(async () => {
  await request("/config/target");
  byId("target").value = "";
  byId("targetConnection").hidden = true;
  targetReady = false;
  showStep(returnToReview ? 4 : 3);
  returnToReview = false;
}));
byId("exit").addEventListener("click", () => perform(async () => {
  await request("/exit");
  document.querySelector("main").textContent = "ツールを終了しました。この画面を閉じてください。";
  byId("exit").remove();
}));
byId("file").addEventListener("change", () => perform(async () => {
  const file = byId("file").files[0];
  if (!file) return;
  payrollPackage = undefined;
  byId("download").hidden = true;
  byId("downloadReview").hidden = true;
  byId("review").replaceChildren();
  byId("file").value = "";
  if (file.size > 8 * 1024 * 1024) throw new Error("8 MB 以下のパッケージを選択してください。");
  let parsed;
  try { parsed = JSON.parse(await file.text()); }
  catch { throw new Error("パッケージの形式を確認してください。"); }
  await inspect(parsed);
  status("出力パッケージを確認しました。");
}));
showStep(0);
