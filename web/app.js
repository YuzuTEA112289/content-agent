"use strict";

const byId = (id) => document.getElementById(id);
const payload = byId("payload");
const message = byId("message");
const runButton = byId("run");
const copy = byId("copy");
const presets = Array.from(document.querySelectorAll(".preset"));
let requestNumber = 0;
let lastScript = "";
const sessionId = "web-" + Date.now().toString(36);
let liveTimer = null;
byId("session-id").textContent = sessionId;

function report(text = "", error = false) {
  message.textContent = text;
  message.hidden = !text;
  message.classList.toggle("error", error);
}

async function readJSON(url, options) {
  const response = await fetch(url, options);
  const data = await response.json();
  if (!response.ok) throw new Error(data.错误 || "请求失败");
  return data;
}

function render(data) {
  const command = data.实时指令;
  const detail = data.决策详情;
  if (data.会话摘要) {
    const repeated = data.会话摘要.重复话题
      .slice(0, 3)
      .map((item) => item.主题 + " " + item.累计频次 + "次")
      .join("、");
    byId("session-summary").textContent =
      "第 " + data.会话摘要.决策轮次 + " 轮；合规拦截 " +
      data.会话摘要.合规拦截轮次 + " 次" + (repeated ? "；重复话题：" + repeated : "");
    byId("session-row").hidden = false;
  } else {
    byId("session-row").hidden = true;
  }
  lastScript = command.建议话术;
  byId("stage").textContent = detail.当前阶段;
  byId("remaining").textContent = detail.剩余秒数 + " 秒";
  byId("script").textContent = lastScript;
  byId("priority").textContent = "优先级 · " + command.优先级;
  byId("priority").classList.toggle("attention", command.优先级 === "高");
  byId("compliance").textContent = "合规 · " + command.合规检查;
  byId("compliance").classList.toggle("attention", command.合规检查 !== "通过");
  byId("action").textContent = command.动作建议;
  byId("reason").textContent = command.触发依据;
  byId("conflict").textContent = detail.冲突处理;
  byId("conflict-row").hidden = !detail.冲突处理;
  byId("findings").textContent = detail.合规命中.map((item) => item.类别).join("、");
  byId("findings-row").hidden = !detail.合规命中.length;
  byId("raw").textContent = JSON.stringify(data, null, 2);
  const items = detail.候选.map((candidate) => {
    const item = document.createElement("li");
    const topic = candidate.主题 ? " · " + candidate.主题 : "";
    item.textContent = candidate.得分 + " 分 · " + candidate.来源 + topic + (candidate.已选 ? "（已选）" : "");
    return item;
  });
  byId("candidates").replaceChildren(...items);
  byId("empty").hidden = true;
  byId("result").hidden = false;
  copy.disabled = !lastScript;
}

function busy(active) {
  runButton.disabled = active;
  byId("result").setAttribute("aria-busy", String(active));
}

function clearResult() {
  lastScript = "";
  copy.disabled = true;
  byId("stage").textContent = "—";
  byId("remaining").textContent = "—";
  byId("result").hidden = true;
  byId("empty").hidden = false;
}

async function decide(id, data) {
  report("正在生成指令…");
  try {
    const sessionPayload = { ...data, 会话ID: sessionId };
    const result = await readJSON("/api/decide", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(sessionPayload),
    });
    if (id !== requestNumber) return;
    render(result);
    report();
  } catch (error) {
    if (id === requestNumber) report(error.message, true);
  } finally {
    if (id === requestNumber) busy(false);
  }
}

function run() {
  let data;
  try {
    data = JSON.parse(payload.value);
  } catch {
    report("快照不是有效的 JSON，请检查引号和逗号。", true);
    return;
  }
  busy(true);
  return decide(++requestNumber, data);
}

async function loadExample(button) {
  const id = ++requestNumber;
  presets.forEach((preset) => preset.setAttribute("aria-pressed", String(preset === button)));
  clearResult();
  busy(true);
  report("正在加载样例…");
  try {
    const sample = await readJSON("/api/examples/" + button.dataset.example);
    if (id !== requestNumber) return;
    payload.value = JSON.stringify(sample, null, 2);
    payload.scrollTop = 0;
    await decide(id, sample);
  } catch (error) {
    if (id === requestNumber) {
      report(error.message, true);
      busy(false);
    }
  }
}

presets.forEach((preset) => preset.addEventListener("click", () => loadExample(preset)));
runButton.addEventListener("click", run);
payload.addEventListener("input", () => {
  requestNumber += 1;
  presets.forEach((preset) => preset.setAttribute("aria-pressed", "false"));
  clearResult();
  busy(false);
  report();
});
payload.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) {
    event.preventDefault();
    if (!runButton.disabled) run();
  }
});
byId("format").addEventListener("click", () => {
  try {
    payload.value = JSON.stringify(JSON.parse(payload.value), null, 2);
    report("JSON 已格式化。");
  } catch {
    report("快照不是有效的 JSON，无法格式化。", true);
  }
});
copy.addEventListener("click", async () => {
  try {
    await navigator.clipboard.writeText(lastScript);
    report("话术已复制。");
  } catch {
    report("复制失败，可选中建议话术后手动复制。", true);
  }
});
async function captureLive() {
  try {
    const data = await readJSON("/api/live/capture", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ 会话ID: sessionId }),
    });
    render(data);
    await refreshLiveStatus();
    report("已采集实时快照并生成指令。");
  } catch (error) {
    byId("live-status").textContent = "采集失败";
    report(error.message, true);
  }
}

async function refreshLiveStatus() {
  const status = await readJSON("/api/live/status/" + sessionId);
  const details = [status.采集状态, "快照校验" + status.快照校验];
  if (status.最近错误) details.push(status.最近错误);
  byId("live-status").textContent = details.join(" · ");
  const connected = status.采集状态 === "已连接";
  byId("live-capture").disabled = !connected;
  byId("live-disconnect").disabled = !connected;
  byId("live-auto").disabled = !connected;
  return status;
}

byId("live-connect").addEventListener("click", async () => {
  const url = byId("live-url").value.trim();
  if (!url) {
    report("请输入直播平台桥接的实时快照地址。", true);
    return;
  }
  try {
    const config = { 会话ID: sessionId, 地址: url };
    const apiKey = byId("live-api-key").value;
    if (apiKey) config.API密钥 = apiKey;
    const status = await readJSON("/api/live/connect", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(config),
    });
    byId("live-status").textContent = status.采集状态 + " · 快照校验" + status.快照校验;
    byId("live-capture").disabled = false;
    byId("live-disconnect").disabled = false;
    byId("live-auto").disabled = false;
    report("桥接服务连接成功，快照格式校验通过。");
  } catch (error) {
    byId("live-status").textContent = "连接失败";
    report(error.message, true);
  }
});
byId("live-capture").addEventListener("click", captureLive);
byId("live-disconnect").addEventListener("click", async () => {
  if (liveTimer) {
    clearInterval(liveTimer);
    liveTimer = null;
  }
  byId("live-auto").checked = false;
  try {
    const status = await readJSON("/api/live/disconnect", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ 会话ID: sessionId }),
    });
    byId("live-status").textContent = status.采集状态;
    byId("live-capture").disabled = true;
    byId("live-disconnect").disabled = true;
    byId("live-auto").disabled = true;
    report("实时采集源已断开。");
  } catch (error) {
    report(error.message, true);
  }
});
byId("live-auto").addEventListener("change", (event) => {
  if (liveTimer) {
    clearInterval(liveTimer);
    liveTimer = null;
  }
  if (event.target.checked) liveTimer = setInterval(captureLive, 3000);
});
readJSON("/health").then((health) => {
  byId("runtime").lastChild.textContent = health.模型已配置 ? "模型已配置" : "离线规则模式";
}).catch(() => {
  byId("runtime").lastChild.textContent = "本地服务不可用";
});
loadExample(presets[0]);
