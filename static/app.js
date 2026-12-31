"use strict";

/* ============================================================
 * 英语四级陪练 · 前端逻辑
 * 采集全部在浏览器端完成：getUserMedia 取画面/麦克风，WebAudio 采 PCM，
 * 线性插值重采样到 16kHz，加 44 字节 WAV 头后交后端做语音转写；
 * 播报用 speechSynthesis。不含任何外部依赖。
 * ============================================================ */

const SAMPLE_RATE = 16000;        // 后端要求：16kHz / 单声道 / 16bit
const FRAME_SIZE = 4096;
const VOICE_THRESHOLD = 0.02;     // 峰值超过它视为「有语音」
const SILENCE_MS = 1200;          // 有语音后静音这么久自动结束
const MAX_RECORD_MS = 20000;      // 单次录音上限
const MIN_SPEECH_MS = 500;        // 太短则提示「说话时间太短」

const LANG_BY_MODE = { sentence: "en", translate: "cn" };
const LANG_LABEL = { en: "英语", cn: "中文" };
const MODE_LABEL = { sentence: "造句", translate: "英译汉" };

const state = {
  mode: "sentence",
  videoStream: null,
  shotUrl: null,      // 当前展示的题目图片（对象 URL）
  result: null,
  busy: false,
  rec: null,
};

const $ = (id) => document.getElementById(id);

/* ---------------------------------------------------------------- 通用 */
function setStatus(text, kind) {
  const bar = $("statusbar");
  bar.textContent = text;
  bar.className = "statusbar" + (kind ? " " + kind : "");
}

function describeError(err) {
  if (!err) return "未知错误";
  if (err.name === "NotAllowedError") return "权限被拒绝，请在地址栏左侧的图标里允许访问";
  if (err.name === "NotFoundError") return "没有找到可用设备";
  if (err.name === "NotReadableError") return "设备被其他程序占用";
  if (err.name === "SecurityError") return "浏览器安全策略阻止了访问";
  if (err.message === "NOT_SUPPORTED") {
    return "当前浏览器不支持录音接口，请改用 Chrome 或 Edge 打开 http://127.0.0.1:8765";
  }
  return err.message || String(err);
}

async function readJson(resp) {
  try {
    return await resp.json();
  } catch (err) {
    throw new Error("服务返回了非 JSON 内容（HTTP " + resp.status + "）");
  }
}

async function postJson(url, body) {
  const resp = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  return readJson(resp);
}

function setLevel(value) {
  $("level-bar").style.width = Math.max(0, Math.min(100, value)) + "%";
}

function refreshButtons() {
  const recording = Boolean(state.rec);
  const busy = state.busy;
  $("btn-camera").disabled = busy || recording;
  $("btn-upload").disabled = busy || recording;
  $("btn-screen").disabled = busy || recording;
  $("btn-shot").disabled = busy || recording || !state.videoStream;
  $("btn-record").disabled = busy;
  $("btn-retry").disabled = busy || recording;
  $("btn-speak").disabled = busy || recording || !state.result;
  $("btn-camera").textContent = state.videoStream ? "关闭摄像头" : "打开摄像头";
  $("btn-record").textContent = recording ? "■ 停止回答" : "● 开始回答";
  $("btn-record").classList.toggle("recording", recording);
  document.querySelectorAll(".mode-btn").forEach((btn) => {
    btn.disabled = busy || recording;
  });
}

/* ---------------------------------------------------------------- 模式 */
function updateModeUi() {
  document.querySelectorAll(".mode-btn").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.mode === state.mode);
  });
  $("lang-tip").textContent = "语音识别：百度 · " + LANG_LABEL[LANG_BY_MODE[state.mode]];
  $("target-word").disabled = state.mode !== "sentence";
}

function bindModeButtons() {
  document.querySelectorAll(".mode-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      if (state.rec) return;
      state.mode = btn.dataset.mode === "translate" ? "translate" : "sentence";
      updateModeUi();
      if (state.mode === "sentence") {
        setStatus("造句模式：用目标词说一句英文；点 OCR 文本里的词可填入目标词。");
      } else {
        setStatus("英译汉模式：看着英文，说出中文意思。");
      }
    });
  });
}

/* ---------------------------------------------------------------- 摄像头 */
async function toggleCamera() {
  if (state.videoStream) {
    closeCamera();
    setStatus("摄像头已关闭。");
    return;
  }
  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
    setStatus("当前浏览器不支持摄像头，请用 Chrome / Edge 打开 http://127.0.0.1:8765。", "error");
    return;
  }
  try {
    const stream = await navigator.mediaDevices.getUserMedia({
      video: { width: { ideal: 1280 }, height: { ideal: 720 } },
      audio: false,
    });
    state.videoStream = stream;
    $("video").srcObject = stream;
    clearShot();          // 准备拍新的一张，先把旧图片收起来
    $("video-hint").classList.add("hidden");
    stream.getVideoTracks().forEach((track) => {
      track.addEventListener("ended", closeCamera);
    });
    setStatus("摄像头已打开：对准书本或屏幕，点「拍照识别」。", "ok");
  } catch (err) {
    setStatus("无法打开摄像头：" + describeError(err) + "；可改用「上传图片」或「截屏识别」。", "error");
  }
  refreshButtons();
}

function closeCamera() {
  if (state.videoStream) {
    state.videoStream.getTracks().forEach((track) => track.stop());
    state.videoStream = null;
  }
  $("video").srcObject = null;
  $("video-hint").classList.toggle("hidden", Boolean(state.shotUrl));
  refreshButtons();
}

/* 已取到的题目图片固定在左框，直到下一次拍照 / 上传 / 截屏 */
function showShot(blob) {
  const img = $("shot-preview");
  if (state.shotUrl) URL.revokeObjectURL(state.shotUrl);
  state.shotUrl = URL.createObjectURL(blob);
  img.src = state.shotUrl;
  img.classList.remove("hidden");
  $("video-hint").classList.add("hidden");
}

function clearShot() {
  const img = $("shot-preview");
  if (state.shotUrl) URL.revokeObjectURL(state.shotUrl);
  state.shotUrl = null;
  img.removeAttribute("src");
  img.classList.add("hidden");
  if (!state.videoStream) $("video-hint").classList.remove("hidden");
}

function canvasToBlob(canvas) {
  return new Promise((resolve) => {
    canvas.toBlob((blob) => resolve(blob), "image/jpeg", 0.92);
  });
}

async function shotPhoto() {
  const video = $("video");
  if (!state.videoStream || !video.videoWidth) {
    setStatus("请先打开摄像头再拍照。", "error");
    return;
  }
  const canvas = document.createElement("canvas");
  canvas.width = video.videoWidth;
  canvas.height = video.videoHeight;
  canvas.getContext("2d").drawImage(video, 0, 0, canvas.width, canvas.height);
  await sendOcr(await canvasToBlob(canvas));
}

/* ---------------------------------------------------------------- 截屏 */
async function captureScreen() {
  if (!navigator.mediaDevices || typeof navigator.mediaDevices.getDisplayMedia !== "function") {
    setStatus("当前浏览器不支持截屏识别，请用 Chrome / Edge，或改用「上传图片」。", "error");
    return;
  }
  let stream;
  try {
    stream = await navigator.mediaDevices.getDisplayMedia({ video: true });
  } catch (err) {
    if (err && err.name === "NotAllowedError") {
      setStatus("已取消截屏。");
    } else {
      setStatus("截屏失败：" + describeError(err), "error");
    }
    return;
  }
  try {
    const video = document.createElement("video");
    video.srcObject = stream;
    video.muted = true;
    await video.play();
    await new Promise((resolve) => setTimeout(resolve, 250));
    if (!video.videoWidth) throw new Error("没有拿到屏幕画面");
    const canvas = document.createElement("canvas");
    canvas.width = video.videoWidth;
    canvas.height = video.videoHeight;
    canvas.getContext("2d").drawImage(video, 0, 0, canvas.width, canvas.height);
    await sendOcr(await canvasToBlob(canvas));
  } catch (err) {
    setStatus("截屏失败：" + describeError(err), "error");
  } finally {
    stream.getTracks().forEach((track) => track.stop());
  }
}

/* ---------------------------------------------------------------- OCR */
async function sendOcr(blob) {
  if (!blob || !blob.size) {
    setStatus("没有拿到图片，请重试。", "error");
    return;
  }
  state.busy = true;
  showShot(blob);       // 图片立刻固定在左框，识别期间也一直可见
  refreshButtons();
  setStatus("正在识别图片里的文字……", "busy");
  try {
    const form = new FormData();
    form.append("image", blob, "photo.jpg");
    const data = await readJson(await fetch("/api/ocr", { method: "POST", body: form }));
    if (!data.ok) {
      setStatus(data.error, "error");
      return;
    }
    const lines = data.lines || [];
    $("ocr-text").value = lines.join("\n");
    renderWordPicker(lines.join("\n"));
    if (state.mode === "sentence" && !$("target-word").value.trim()) {
      const first = lines[0] || "";
      const match = first.match(/[A-Za-z][A-Za-z'-]*/);
      if (match) $("target-word").value = match[0];
    }
    setStatus("识别到 " + lines.length + " 行文字，可在左栏直接修改后再开口练习。", "ok");
  } catch (err) {
    setStatus("识别请求失败：" + describeError(err), "error");
  } finally {
    state.busy = false;
    refreshButtons();
  }
}

function renderWordPicker(text) {
  const box = $("wordpick");
  box.innerHTML = "";
  const seen = new Set();
  const words = [];
  (text.match(/[A-Za-z][A-Za-z'-]{2,}/g) || []).forEach((word) => {
    const key = word.toLowerCase();
    if (seen.has(key)) return;
    seen.add(key);
    words.push(word);
  });
  words.slice(0, 40).forEach((word) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.textContent = word;
    btn.addEventListener("click", () => {
      $("target-word").value = word;
      setStatus("目标词已填入：" + word, "ok");
    });
    box.appendChild(btn);
  });
}

function bindUpload() {
  $("btn-upload").addEventListener("click", () => $("file-input").click());
  $("file-input").addEventListener("change", async (event) => {
    const file = event.target.files && event.target.files[0];
    event.target.value = "";
    if (!file) return;
    await sendOcr(file);
  });
}

/* ---------------------------------------------------------------- 录音 */
function resampleTo16k(input, inRate) {
  if (inRate === SAMPLE_RATE) return input;
  const ratio = inRate / SAMPLE_RATE;
  const outLength = Math.floor(input.length / ratio);
  const out = new Float32Array(outLength);
  for (let i = 0; i < outLength; i += 1) {
    const pos = i * ratio;
    const left = Math.floor(pos);
    const right = Math.min(left + 1, input.length - 1);
    const frac = pos - left;
    out[i] = input[left] * (1 - frac) + input[right] * frac;
  }
  return out;
}

function writeAscii(view, offset, text) {
  for (let i = 0; i < text.length; i += 1) {
    view.setUint8(offset + i, text.charCodeAt(i));
  }
}

function encodeWav(samples) {
  const buffer = new ArrayBuffer(44 + samples.length * 2);
  const view = new DataView(buffer);
  writeAscii(view, 0, "RIFF");
  view.setUint32(4, 36 + samples.length * 2, true);
  writeAscii(view, 8, "WAVE");
  writeAscii(view, 12, "fmt ");
  view.setUint32(16, 16, true);          // fmt 块大小
  view.setUint16(20, 1, true);           // PCM
  view.setUint16(22, 1, true);           // 单声道
  view.setUint32(24, SAMPLE_RATE, true);
  view.setUint32(28, SAMPLE_RATE * 2, true);  // 字节率
  view.setUint16(32, 2, true);           // 块对齐
  view.setUint16(34, 16, true);          // 位深
  writeAscii(view, 36, "data");
  view.setUint32(40, samples.length * 2, true);
  let offset = 44;
  for (let i = 0; i < samples.length; i += 1) {
    const s = Math.max(-1, Math.min(1, samples[i]));
    view.setInt16(offset, s < 0 ? s * 0x8000 : s * 0x7fff, true);
    offset += 2;
  }
  return buffer;
}

function wavToBase64(samples) {
  const bytes = new Uint8Array(encodeWav(samples));
  let binary = "";
  const step = 0x8000;
  for (let i = 0; i < bytes.length; i += step) {
    binary += String.fromCharCode.apply(null, bytes.subarray(i, i + step));
  }
  return window.btoa(binary);
}

function openMicrophone() {
  if (navigator.mediaDevices && navigator.mediaDevices.getUserMedia) {
    return navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true },
    });
  }
  // 部分旧内核（360 / QQ 浏览器兼容模式）只有前缀接口
  const legacy = navigator.getUserMedia
    || navigator.webkitGetUserMedia
    || navigator.mozGetUserMedia;
  if (!legacy) {
    return Promise.reject(new Error("NOT_SUPPORTED"));
  }
  return new Promise((resolve, reject) => {
    legacy.call(navigator, { audio: true }, resolve, reject);
  });
}

async function startRecording() {
  const Ctx = window.AudioContext || window.webkitAudioContext;
  if (!Ctx) {
    setStatus("当前浏览器不支持 WebAudio，无法录音；请改用 Chrome 或 Edge 打开 http://127.0.0.1:8765。", "error");
    return;
  }

  let stream;
  setStatus("正在请求麦克风权限……浏览器弹出授权时请点「允许」。", "busy");
  const micPromise = openMicrophone();
  const hintTimer = window.setTimeout(() => {
    setStatus("仍在等待麦克风授权：请点地址栏的「允许」；若没有弹窗，检查地址栏左侧图标与系统隐私设置，或刷新页面重试。", "busy");
  }, 8000);
  try {
    stream = await micPromise;
  } catch (err) {
    window.clearTimeout(hintTimer);
    setStatus("无法使用麦克风：" + describeError(err), "error");
    refreshButtons();
    return;
  }
  window.clearTimeout(hintTimer);

  const ctx = new Ctx();
  try {
    await ctx.resume();
  } catch (err) {
    // 部分浏览器在用户手势后自动恢复，失败也不影响后续采集
  }

  const session = {
    stream: stream,
    ctx: ctx,
    source: ctx.createMediaStreamSource(stream),
    inRate: ctx.sampleRate,
    frames: [],
    hasVoice: false,
    lastVoiceAt: 0,
    startedAt: performance.now(),
    active: true,
    received: 0,        // 收到的音频帧数，用于判断「麦克风到底有没有声音」
    closers: [],        // 断开采集节点的函数
    watchdog: 0,
    engine: "unknown",
  };

  const handleSamples = (input) => {
    if (!session.active) return;
    session.received += 1;
    const samples = resampleTo16k(input, session.inRate);
    session.frames.push(samples);

    let peak = 0;
    for (let i = 0; i < samples.length; i += 1) {
      const value = samples[i] < 0 ? -samples[i] : samples[i];
      if (value > peak) peak = value;
    }
    setLevel(Math.min(100, Math.round(peak * 300)));

    const now = performance.now();
    if (peak > VOICE_THRESHOLD) {
      session.hasVoice = true;
      session.lastVoiceAt = now;
    }
    const elapsed = now - session.startedAt;
    const silence = now - session.lastVoiceAt;
    if ((session.hasVoice && silence >= SILENCE_MS) || elapsed >= MAX_RECORD_MS) {
      finishRecording();
    }
  };

  // 优先 AudioWorklet（新内核更稳定），失败再退回 ScriptProcessor
  try {
    if (!ctx.audioWorklet || typeof AudioWorkletNode !== "function") {
      throw new Error("worklet unavailable");
    }
    await ctx.audioWorklet.addModule("/static/recorder-worklet.js");
    const node = new AudioWorkletNode(ctx, "pcm-recorder");
    node.port.onmessage = (event) => handleSamples(event.data);
    session.source.connect(node);
    node.connect(ctx.destination);
    session.closers.push(() => {
      node.port.onmessage = null;
      node.disconnect();
    });
    session.engine = "worklet";
  } catch (err) {
    const processor = ctx.createScriptProcessor(FRAME_SIZE, 1, 1);
    processor.onaudioprocess = (event) => handleSamples(event.inputBuffer.getChannelData(0));
    session.source.connect(processor);
    processor.connect(ctx.destination);   // Chrome 需要接到输出才会触发回调
    session.closers.push(() => {
      processor.onaudioprocess = null;
      processor.disconnect();
    });
    session.engine = "script";
  }

  // 看门狗：2.5 秒一帧都没收到，说明麦克风没出数据，直接给出可操作提示
  session.watchdog = window.setTimeout(() => {
    if (!session.active || session.received > 0) return;
    setStatus("没有收到麦克风声音：请确认系统默认输入设备、浏览器已允许麦克风；仍不行请改用 Chrome / Edge。", "error");
    finishRecording();
  }, 2500);

  state.rec = session;
  refreshButtons();
  setStatus("正在听你说（" + LANG_LABEL[LANG_BY_MODE[state.mode]] + "）……说完停顿约 1.2 秒自动结束。", "busy");
}

async function finishRecording() {
  const session = state.rec;
  if (!session || !session.active) return;
  session.active = false;
  state.rec = null;
  if (session.watchdog) window.clearTimeout(session.watchdog);

  (session.closers || []).forEach((closer) => {
    try {
      closer();
    } catch (err) {
      // 已经断开
    }
  });
  try {
    session.source.disconnect();
  } catch (err) {
    // 已经断开
  }
  try {
    await session.ctx.close();
  } catch (err) {
    // 已经关闭
  }
  session.stream.getTracks().forEach((track) => track.stop());

  setLevel(0);
  refreshButtons();

  const total = session.frames.reduce((sum, frame) => sum + frame.length, 0);
  const seconds = total / SAMPLE_RATE;
  if (!session.hasVoice || seconds < MIN_SPEECH_MS / 1000) {
    if (session.received === 0) {
      setStatus("麦克风没有采集到任何数据：请检查系统默认输入设备与浏览器授权，或改用 Chrome / Edge。", "error");
    } else {
      setStatus("没听到有效语音（不足 0.5 秒）：请靠近麦克风、提高音量再试，说话时音量条应有跳动。", "error");
    }
    return;
  }

  const samples = new Float32Array(total);
  let offset = 0;
  session.frames.forEach((frame) => {
    samples.set(frame, offset);
    offset += frame.length;
  });
  session.frames = [];

  state.busy = true;
  refreshButtons();
  setStatus("正在识别你说的话……", "busy");
  try {
    const data = await postJson("/api/asr", { wav: wavToBase64(samples), lang: LANG_BY_MODE[state.mode] });
    if (!data.ok) {
      setStatus(data.error, "error");
      return;
    }
    $("answer-text").value = data.text;
    setStatus("识别完成，正在批改……", "busy");
    await submitGrade(data.text);
  } catch (err) {
    setStatus("语音识别请求失败：" + describeError(err), "error");
  } finally {
    state.busy = false;
    refreshButtons();
  }
}

/* ---------------------------------------------------------------- 批改 */
function collectSource() {
  const text = $("ocr-text").value.trim();
  if (state.mode === "sentence") {
    const word = $("target-word").value.trim();
    if (word) return word;
    const firstLine = text.split("\n").map((line) => line.trim()).filter(Boolean)[0];
    return firstLine || "";
  }
  return text;
}

async function submitGrade(answer) {
  const source = collectSource();
  if (!source) {
    setStatus("还没有题目：请先拍照识别，或在左栏手动输入要练习的英文。", "error");
    return;
  }
  const text = (answer || $("answer-text").value || "").trim();
  if (!text) {
    setStatus("还没有回答内容，请先点「开始回答」。", "error");
    return;
  }
  try {
    const data = await postJson("/api/grade", {
      mode: state.mode,
      source: source,
      answer: text,
      word: $("target-word").value.trim(),
    });
    if (!data.ok) {
      setStatus(data.error, "error");
      return;
    }
    renderResult(data.result, data.engine);
    setStatus("批改完成（" + (data.engine === "llm" ? "大模型批改" : "本地粗略评分") + "）。", "ok");
    await loadHistory();
  } catch (err) {
    setStatus("批改请求失败：" + describeError(err), "error");
  }
}

function renderResult(result, engine) {
  state.result = result || null;
  const score = result && typeof result.score === "number" ? result.score : 0;
  const scoreEl = $("score");
  scoreEl.textContent = String(score);
  scoreEl.className = "score " + (score >= 80 ? "good" : score >= 60 ? "mid" : "bad");
  $("score-note").textContent = engine === "llm" ? "大模型批改 · CET-4 老师视角" : "本地粗略评分（未配置大模型 Key）";
  $("r-corrected").textContent = (result && result.corrected) || "—";
  $("r-better").textContent = (result && result.better) || "—";
  $("r-comment").textContent = (result && result.comment) || "—";

  const list = $("r-errors");
  list.innerHTML = "";
  const errors = (result && result.errors) || [];
  if (!errors.length) {
    const li = document.createElement("li");
    li.textContent = "没有明显错误";
    list.appendChild(li);
  } else {
    errors.forEach((item) => {
      const li = document.createElement("li");
      li.textContent = item;
      list.appendChild(li);
    });
  }
  refreshButtons();
}

/* ---------------------------------------------------------------- 播报 */
function speakComment() {
  const synth = window.speechSynthesis;
  if (!synth) {
    setStatus("当前浏览器不支持语音播报。", "error");
    return;
  }
  if (!state.result) return;
  synth.cancel();
  const parts = ["得分 " + state.result.score + " 分。"];
  if (state.result.comment) parts.push(state.result.comment);
  if (state.result.corrected && state.mode === "translate") parts.push(state.result.corrected);
  const utter = new SpeechSynthesisUtterance(parts.join(""));
  utter.lang = "zh-CN";
  utter.rate = 1;
  const voices = synth.getVoices() || [];
  const zh = voices.find((voice) => /^zh[-_]CN/i.test(voice.lang)) || voices.find((voice) => /^zh/i.test(voice.lang));
  if (zh) utter.voice = zh;
  synth.speak(utter);
}

function resetForRetry() {
  if (window.speechSynthesis) window.speechSynthesis.cancel();
  $("answer-text").value = "";
  state.result = null;
  $("score").textContent = "--";
  $("score").className = "score";
  $("score-note").textContent = "还没有批改结果";
  $("r-corrected").textContent = "—";
  $("r-better").textContent = "—";
  $("r-comment").textContent = "—";
  $("r-errors").innerHTML = "<li>—</li>";
  setStatus("题目已保留，点「开始回答」再来一次。");
  refreshButtons();
}

/* ---------------------------------------------------------------- 记录 */
function appendCell(row, text, className) {
  const cell = document.createElement("td");
  cell.textContent = text;
  if (className) cell.className = className;
  row.appendChild(cell);
}

function renderHistory(items) {
  const body = $("history-body");
  body.innerHTML = "";
  if (!items.length) {
    const row = document.createElement("tr");
    const cell = document.createElement("td");
    cell.colSpan = 4;
    cell.className = "empty";
    cell.textContent = "暂无记录";
    row.appendChild(cell);
    body.appendChild(row);
    return;
  }
  items.forEach((item) => {
    const score = item.result && typeof item.result.score === "number" ? item.result.score : 0;
    const row = document.createElement("tr");
    appendCell(row, item.time || "", "");
    appendCell(row, MODE_LABEL[item.mode] || item.mode || "", "");
    appendCell(row, String(score), "score-cell " + (score >= 80 ? "good" : score >= 60 ? "mid" : "bad"));
    const summary = (item.source || "").replace(/\s+/g, " ").slice(0, 40);
    appendCell(row, summary || "—", "");
    body.appendChild(row);
  });
}

async function loadHistory() {
  try {
    const data = await readJson(await fetch("/api/history"));
    if (!data.ok) {
      setStatus(data.error, "error");
      return;
    }
    renderHistory(data.items || []);
  } catch (err) {
    setStatus("读取今日记录失败：" + describeError(err), "error");
  }
}

/* ---------------------------------------------------------------- 状态 */
function setChip(id, label, configured) {
  const chip = $(id);
  chip.textContent = label + "：" + (configured ? "已配置" : "未配置");
  chip.className = "chip " + (configured ? "on" : "off");
}

async function loadStatus() {
  try {
    const data = await readJson(await fetch("/api/status"));
    if (!data.ok) return;
    setChip("chip-llm", "大模型", Boolean(data.llm));
    setChip("chip-ocr", "OCR", Boolean(data.ocr));
    if (!data.ocr) {
      setStatus("未配置百度密钥：拍照识别与语音转写会失败，请在 .env 里填好 BAIDU_OCR_API_KEY / "
        + "BAIDU_OCR_SECRET_KEY 再重启服务。", "error");
    } else if (!data.llm) {
      setStatus("未配置大模型 Key：批改会降级为本地粗略评分，仍可正常练习。");
    }
  } catch (err) {
    setStatus("读取服务状态失败：" + describeError(err), "error");
  }
}

/* ---------------------------------------------------------------- 启动 */
function init() {
  bindModeButtons();
  updateModeUi();
  refreshButtons();

  $("btn-camera").addEventListener("click", toggleCamera);
  $("btn-shot").addEventListener("click", shotPhoto);
  $("btn-screen").addEventListener("click", captureScreen);
  bindUpload();

  $("btn-record").addEventListener("click", () => {
    if (state.rec) {
      finishRecording();
    } else {
      startRecording();
    }
  });
  $("btn-speak").addEventListener("click", speakComment);
  $("btn-retry").addEventListener("click", resetForRetry);
  $("ocr-text").addEventListener("input", (event) => renderWordPicker(event.target.value));

  window.addEventListener("beforeunload", () => {
    if (state.videoStream) state.videoStream.getTracks().forEach((track) => track.stop());
  });

  loadStatus();
  loadHistory();
}

init();
