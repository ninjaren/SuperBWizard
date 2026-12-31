// Button Wizard 介紹頁的互動：F10 示範，以及點截圖放大。
"use strict";

// ---------------------------------------------------------------------------
// F10 示範：重播範例腳本 text_reader 的執行過程
// ---------------------------------------------------------------------------
const stage = document.getElementById("stage");
const runButton = document.getElementById("run");
const runLabel = document.getElementById("run-label");
const logBox = document.getElementById("log");
const typed = document.getElementById("typed");

// 每一步：line 要標示的程式行、hit 收據上要標示的文字、logs 要寫進日誌的訊息
const STEPS = [
  { line: 0, logs: ["讀到 6 行文字"] },
  { line: 1, hit: 1, logs: ["訂單編號：A-20261215-007"] },
  { line: 2, hit: 2, logs: ["鍵盤 1,290 元 → 1290", "滑鼠 590 元 → 590", "運費 60 元 → 60"] },
  { line: 3, logs: ["總金額：1940 元"] },
  { line: 4, hit: 4, logs: ["找到「確認」，在背景點擊"] },
  { line: 5, type: " 已確認", logs: ["完成"] },
];

let runId = 0;        // 每次執行換一個號碼；號碼不同就表示那次執行已經被停止
let running = false;

const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

/** 在日誌最下面加一行；cls 是樣式名稱（sys = 系統訊息）。 */
function addLog(text, cls = "") {
  const p = document.createElement("p");
  p.textContent = text;
  p.className = cls;
  logBox.append(p);
  logBox.scrollTop = logBox.scrollHeight;
}

/** 標示符合 selector 的元素，並取消其他的標示。 */
function highlight(selector) {
  stage.querySelectorAll(".on").forEach((el) => el.classList.remove("on"));
  if (selector) stage.querySelectorAll(selector).forEach((el) => el.classList.add("on"));
}

/** 切換執行狀態，按鈕的文字與按下的樣子跟著改變。 */
function setRunning(on) {
  running = on;
  runLabel.textContent = on ? "停止" : "再執行一次";
  runButton.classList.toggle("down", on);
}

/** 依序播放每一步；中途被停止時直接離開。 */
async function play() {
  const id = ++runId;
  setRunning(true);
  logBox.replaceChildren();
  typed.textContent = "";
  addLog("=== 開始執行 ===", "sys");
  for (const step of STEPS) {
    highlight(`[data-line="${step.line}"]` + (step.hit ? `, [data-hit="${step.hit}"]` : ""));
    for (const ch of step.type ?? "") {          // 一個字一個字打出來
      await wait(130);
      if (id !== runId) return;
      typed.textContent += ch;
    }
    for (const text of step.logs) {
      await wait(320);
      if (id !== runId) return;
      addLog(text);
    }
    await wait(450);
    if (id !== runId) return;
  }
  highlight("");
  addLog("=== 執行完畢 ===", "sys");
  setRunning(false);
}

/** 停止：換掉號碼，正在播放的那一次就會結束。 */
function stop() {
  runId++;
  highlight("");
  addLog("=== 已停止 ===", "sys");
  setRunning(false);
}

const toggle = () => (running ? stop() : play());
runButton.addEventListener("click", toggle);

// 示範區看得到時，鍵盤的 F10 也有效；其他時候不攔截，保留瀏覽器原本的行為
let stageVisible = false;
new IntersectionObserver(([entry]) => { stageVisible = entry.isIntersecting; }, { threshold: 0.3 }).observe(stage);
addEventListener("keydown", (event) => {
  if (event.key !== "F10" || event.repeat || !(stageVisible || running)) return;
  event.preventDefault();
  toggle();
});

// ---------------------------------------------------------------------------
// 點截圖放大
// ---------------------------------------------------------------------------
const viewer = document.getElementById("viewer");
const viewerImage = document.getElementById("viewer-img");

document.querySelectorAll(".shot").forEach((link) => {
  link.addEventListener("click", (event) => {
    if (event.ctrlKey || event.metaKey || event.shiftKey) return;   // 想在新分頁開啟時不攔截
    event.preventDefault();
    viewerImage.src = link.href;
    viewerImage.alt = link.querySelector("img").alt;
    viewer.showModal();
  });
});
document.getElementById("viewer-close").addEventListener("click", () => viewer.close());
// 點圖片以外的地方也會關閉（Esc 由瀏覽器處理）
viewer.addEventListener("click", (event) => { if (event.target === viewer) viewer.close(); });
