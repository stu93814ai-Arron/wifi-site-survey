const $ = (id) => document.getElementById(id);
const UNSEEN = -110;
const HEAT_RADIUS_SCALE = 0.65;

const state = {
  project: null,
  floorId: null,
  tool: "pan",
  band: "best",
  networks: [],
  wifi: null,
  image: null,
  imageToken: 0,
  camera: { x: 0, y: 0, scale: 1 },
  fitScale: 1,
  selected: null,
  draft: null,
  drawing: null,
  recording: null,
  recordGen: 0,
  drag: null,
  pointer: null,
  heatVersion: 1,
  heatCache: {},
  dirty: false,
  editGen: 0,
  saveTimer: 0,
  modal: false,
  filling: false,
  scanning: false,
};

function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (ch) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[ch]));
}

function uid() {
  return crypto.randomUUID().replaceAll("-", "");
}

function clamp(value, min, max) {
  return Math.min(max, Math.max(min, value));
}

function toast(message, holdMs) {
  const node = $("toast");
  node.textContent = message;
  node.classList.remove("hidden");
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => node.classList.add("hidden"), holdMs || 3400);
}

async function api(path, options = {}) {
  const opts = { method: options.method || "GET" };
  if (options.body instanceof FormData) {
    opts.body = options.body;
    opts.method = options.method || "POST";
  } else if (options.body !== undefined) {
    opts.method = options.method || "POST";
    opts.headers = { "Content-Type": "application/json" };
    opts.body = JSON.stringify(options.body);
  }
  const response = await fetch(path, opts);
  if (!response.ok) {
    let message = "操作沒有完成";
    try {
      const data = await response.json();
      message = data.detail || message;
    } catch {
      /* 保留預設訊息 */
    }
    throw new Error(message);
  }
  const type = response.headers.get("content-type") || "";
  if (type.includes("application/pdf")) return response.blob();
  if (type.includes("application/json")) return response.json();
  return null;
}

function currentFloor() {
  if (!state.project || !state.floorId) return null;
  return state.project.floors.find((floor) => floor.id === state.floorId) || null;
}

function imageSize() {
  if (!state.image) return null;
  return { w: state.image.naturalWidth, h: state.image.naturalHeight };
}

function touch() {
  if (!state.project) return;
  state.dirty = true;
  state.editGen += 1;
  const gen = state.editGen;
  clearTimeout(state.saveTimer);
  state.saveTimer = setTimeout(() => saveGen(gen), 700);
  updateSaveLabel();
}

async function saveGen(gen) {
  if (!state.project) return;
  updateSaveLabel("儲存中…");
  try {
    await api(`/api/projects/${state.project.id}`, {
      method: "PUT",
      body: state.project,
    });
    if (state.editGen === gen) {
      state.dirty = false;
      updateSaveLabel();
    }
  } catch (error) {
    updateSaveLabel();
    toast(error.message);
    throw error;
  }
}

async function flushSave() {
  clearTimeout(state.saveTimer);
  if (!state.project || !state.dirty) return;
  await saveGen(state.editGen);
}

function updateSaveLabel(text) {
  const node = $("saveState");
  if (!state.project) {
    node.textContent = "尚未開啟";
    return;
  }
  node.textContent = text || (state.dirty ? "尚未儲存" : "已儲存");
}

function showEmpty() {
  $("empty").classList.remove("hidden");
  $("workspace").classList.add("hidden");
  $("projectTitle").textContent = "尚未開啟專案";
  updateSaveLabel();
}

function showWorkspace() {
  $("empty").classList.add("hidden");
  $("workspace").classList.remove("hidden");
}

function fillForm() {
  const project = state.project;
  if (!project) return;
  state.filling = true;
  $("siteName").value = project.siteName || "";
  $("address").value = project.address || "";
  $("surveyor").value = project.surveyor || "";
  $("date").value = project.date || "";
  $("thGreen").value = project.thresholds.green;
  $("thRed").value = project.thresholds.red;
  $("heatRadius").value = project.heatRadius;
  $("interval").value = String(project.sampleIntervalMs);
  $("projectTitle").textContent = project.siteName || "未命名場所";
  state.filling = false;
  updateRadiusWord();
  updateGradient();
  updateLegend();
}

function normalizeProject(project) {
  let changed = false;
  for (const floor of project.floors) {
    floor.routes = floor.routes.filter((route) => {
      if (route.status === "recording") {
        route.status = "needs_path";
        changed = true;
      }
      if (route.status !== "ready" && (!route.samples || route.samples.length === 0)) {
        changed = true;
        return false;
      }
      return true;
    });
  }
  return changed;
}

async function openProject(id) {
  if (state.recording) {
    toast("請先停止錄製。");
    return;
  }
  const project = await api(`/api/projects/${id}`);
  const changed = normalizeProject(project);
  state.project = project;
  state.floorId = project.floors[0]?.id || null;
  state.selected = null;
  state.draft = null;
  state.drawing = null;
  state.dirty = changed;
  state.editGen += 1;
  showWorkspace();
  fillForm();
  renderFloorList();
  renderSsidPick();
  renderDetail();
  renderRecordList();
  updateSaveLabel();
  await loadCurrentImage();
  if (changed) touch();
  updateStatus();
}

async function loadCurrentImage() {
  const floor = currentFloor();
  const token = ++state.imageToken;
  state.image = null;
  state.heatCache = {};
  draw();
  if (!floor || !state.project) return;
  const image = new Image();
  image.src = `/api/projects/${state.project.id}/floors/${floor.id}/image?v=${encodeURIComponent(floor.file)}`;
  try {
    await image.decode();
  } catch {
    if (token === state.imageToken) toast("平面圖載入失敗。");
    return;
  }
  if (token !== state.imageToken) return;
  state.image = image;
  requestAnimationFrame(() => {
    fit();
    draw();
  });
}

function selectFloor(id, keepList = false) {
  if (!state.project || id === state.floorId) return;
  if (state.recording) return toast("請先停止錄製。");
  if (state.drawing) return toast("請先完成正在畫的路線。");
  state.floorId = id;
  state.selected = null;
  state.draft = null;
  if (keepList) {
    for (const row of $("floorList").querySelectorAll(".floor")) {
      row.classList.toggle("on", row.dataset.id === id);
    }
  } else {
    renderFloorList();
  }
  renderDetail();
  renderRecordList();
  loadCurrentImage();
}

function metric(reading, band = state.band) {
  if (!reading || !reading.seen || !reading.best) return { seen: false, value: null, band: "" };
  if (band === "best") return { seen: true, value: reading.best.rssi, band: reading.best.band };
  const item = reading.bands?.[band];
  if (!item) return { seen: false, value: null, band };
  return { seen: true, value: item.rssi, band };
}

function statusOf(reading, band = state.band) {
  const value = metric(reading, band);
  const thresholds = state.project?.thresholds || { green: -67, red: -80 };
  if (!value.seen) return { key: "down", label: "斷線" };
  if (value.value >= thresholds.green) return { key: "good", label: "優良" };
  if (value.value >= thresholds.red) return { key: "mid", label: "勉強" };
  return { key: "poor", label: "不足" };
}

function colorize(value, thresholds) {
  const green = [31, 157, 85];
  const yellow = [226, 179, 64];
  const red = [225, 93, 76];
  const black = [17, 20, 24];
  if (value == null || value <= UNSEEN + 1) return black;
  if (value >= thresholds.green) {
    const t = clamp((value - thresholds.green) / 22, 0, 1);
    return mix(green, [18, 120, 68], t);
  }
  if (value >= thresholds.red) {
    const span = thresholds.green - thresholds.red;
    if (span <= 0) return yellow;
    const fromGreen = (thresholds.green - value) / span;
    const blend = 0.25;
    if (fromGreen <= blend) return mix(green, yellow, fromGreen / blend);
    if (fromGreen >= 1 - blend) return mix(yellow, red, (fromGreen - (1 - blend)) / blend);
    return yellow;
  }
  const t = clamp((thresholds.red - value) / (thresholds.red - UNSEEN), 0, 1);
  return mix(red, black, t);
}

function mix(a, b, t) {
  const ratio = clamp(t, 0, 1);
  return a.map((channel, index) => Math.round(channel + (b[index] - channel) * ratio));
}

function cssColor(rgb, alpha = 1) {
  return `rgba(${rgb[0]}, ${rgb[1]}, ${rgb[2]}, ${alpha})`;
}

function placeSamples(route) {
  const points = route.points || [];
  const samples = (route.samples || []).filter((sample) => sample.reading);
  if (points.length < 2 || samples.length === 0) return [];
  const lengths = [];
  let total = 0;
  for (let index = 0; index < points.length - 1; index += 1) {
    const length = Math.hypot(points[index + 1].x - points[index].x, points[index + 1].y - points[index].y);
    lengths.push(length);
    total += length;
  }
  const start = samples[0].t;
  const span = samples[samples.length - 1].t - start;
  return samples.map((sample, index) => {
    const fraction = samples.length === 1 ? 0 : span > 0 ? (sample.t - start) / span : index / (samples.length - 1);
    let remain = fraction * total;
    for (let segment = 0; segment < lengths.length; segment += 1) {
      if (remain <= lengths[segment] || segment === lengths.length - 1) {
        const ratio = lengths[segment] === 0 ? 0 : Math.min(1, remain / lengths[segment]);
        return {
          x: points[segment].x + (points[segment + 1].x - points[segment].x) * ratio,
          y: points[segment].y + (points[segment + 1].y - points[segment].y) * ratio,
          reading: sample.reading,
        };
      }
      remain -= lengths[segment];
    }
    return { x: points.at(-1).x, y: points.at(-1).y, reading: sample.reading };
  });
}

function collectSamples(floor, band, scope = { spots: true, routeId: "" }) {
  const samples = [];
  if (scope.spots !== false) {
    for (const spot of floor.spots) {
      const value = metric(spot.reading, band);
      samples.push({ x: spot.x, y: spot.y, v: value.seen ? value.value : UNSEEN });
    }
  }
  const routes = scope.routeId
    ? floor.routes.filter((route) => route.id === scope.routeId)
    : [];
  for (const route of routes) {
    if (route.status !== "ready") continue;
    for (const point of placeSamples(route)) {
      const value = metric(point.reading, band);
      samples.push({ x: point.x, y: point.y, v: value.seen ? value.value : UNSEEN });
    }
  }
  return samples;
}

function buildHeat(samples, radiusNorm, aspect, longSide) {
  if (!samples.length) return null;
  let width;
  let height;
  if (aspect >= 1) {
    width = longSide;
    height = Math.max(8, Math.round(longSide / aspect));
  } else {
    height = longSide;
    width = Math.max(8, Math.round(longSide * aspect));
  }
  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = height;
  const ctx = canvas.getContext("2d", { willReadFrequently: true });
  const image = ctx.createImageData(width, height);
  const radius = Math.max(8, radiusNorm * Math.hypot(width, height) * HEAT_RADIUS_SCALE);
  const cell = radius;
  const buckets = new Map();
  const points = samples.map((sample) => ({
    x: sample.x * (width - 1),
    y: sample.y * (height - 1),
    v: sample.v,
  }));
  for (const point of points) {
    const key = `${Math.floor(point.x / cell)},${Math.floor(point.y / cell)}`;
    if (!buckets.has(key)) buckets.set(key, []);
    buckets.get(key).push(point);
  }
  const thresholds = state.project.thresholds;
  for (let y = 0; y < height; y += 1) {
    for (let x = 0; x < width; x += 1) {
      const cx = Math.floor(x / cell);
      const cy = Math.floor(y / cell);
      let weight = 0;
      let total = 0;
      let nearest = Infinity;
      for (let oy = -1; oy <= 1; oy += 1) {
        for (let ox = -1; ox <= 1; ox += 1) {
          const group = buckets.get(`${cx + ox},${cy + oy}`);
          if (!group) continue;
          for (const point of group) {
            const distance = Math.hypot(point.x - x, point.y - y);
            if (distance < nearest) nearest = distance;
            if (distance > radius) continue;
            if (distance < 1) {
              total = point.v;
              weight = 1;
              nearest = 0;
              ox = 2;
              oy = 2;
              break;
            }
            const sampleWeight = 1 / (distance * distance);
            weight += sampleWeight;
            total += sampleWeight * point.v;
          }
        }
      }
      const offset = (y * width + x) * 4;
      if (!weight) continue;
      const rgb = colorize(total / weight, thresholds);
      const fade = nearest > radius * 0.75
        ? Math.max(0, 1 - (nearest - radius * 0.75) / (radius * 0.25))
        : 1;
      image.data[offset] = rgb[0];
      image.data[offset + 1] = rgb[1];
      image.data[offset + 2] = rgb[2];
      image.data[offset + 3] = Math.round(158 * fade);
    }
  }
  ctx.putImageData(image, 0, 0);
  return canvas;
}

function ensureHeat(floor, aspect, longSide, band, scope) {
  const heatScope = scope || { spots: true, routeId: "" };
  const scopeKey = `${heatScope.spots !== false ? "spots" : "nos"}:${heatScope.routeId || ""}`;
  const cache = state.heatCache;
  const thresholds = state.project.thresholds;
  if (
    cache.canvas &&
    cache.floorId === floor.id &&
    cache.version === state.heatVersion &&
    cache.band === band &&
    cache.radius === state.project.heatRadius &&
    cache.green === thresholds.green &&
    cache.red === thresholds.red &&
    cache.longSide === longSide &&
    cache.scopeKey === scopeKey
  ) {
    return cache.canvas;
  }
  const canvas = buildHeat(collectSamples(floor, band, heatScope), state.project.heatRadius, aspect, longSide);
  state.heatCache = {
    canvas,
    floorId: floor.id,
    version: state.heatVersion,
    band,
    radius: state.project.heatRadius,
    green: thresholds.green,
    red: thresholds.red,
    longSide,
    scopeKey,
  };
  return canvas;
}

function bumpHeat() {
  state.heatVersion += 1;
}

function draw() {
  const canvas = $("map");
  const ctx = canvas.getContext("2d");
  const rect = canvas.getBoundingClientRect();
  const dpr = window.devicePixelRatio || 1;
  const pixelWidth = Math.max(1, Math.round(rect.width * dpr));
  const pixelHeight = Math.max(1, Math.round(rect.height * dpr));
  if (canvas.width !== pixelWidth || canvas.height !== pixelHeight) {
    canvas.width = pixelWidth;
    canvas.height = pixelHeight;
  }
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, rect.width, rect.height);
  ctx.fillStyle = "#0c1016";
  ctx.fillRect(0, 0, rect.width, rect.height);
  const floor = currentFloor();
  const size = imageSize();
  if (!floor || !size) {
    ctx.fillStyle = "#93a3b8";
    ctx.font = "16px Microsoft JhengHei UI, Segoe UI";
    ctx.textAlign = "center";
    ctx.fillText(floor ? "平面圖載入中…" : "匯入平面圖後，就能在上面標定點與路線", rect.width / 2, rect.height / 2);
    updateZoom();
    return;
  }
  const frame = {
    x: state.camera.x,
    y: state.camera.y,
    w: size.w * state.camera.scale,
    h: size.h * state.camera.scale,
  };
  const shownRouteId = state.drawing
    ? ""
    : (state.selected?.type === "route" ? state.selected.id : "");
  paintFloor(ctx, floor, state.image, frame, {
    band: state.band,
    heat: $("showHeat").checked,
    heatSize: 300,
    heatScope: shownRouteId ? { spots: false, routeId: shownRouteId } : { spots: true, routeId: "" },
    labels: true,
    marker: 8,
    line: 3,
    font: 12,
    selected: state.selected,
    onlyRouteId: shownRouteId,
    draft: state.draft,
    drawing: state.drawing,
    pointer: state.pointer,
  });
  updateZoom();
}

function paintFloor(ctx, floor, image, frame, options) {
  ctx.save();
  ctx.beginPath();
  ctx.rect(frame.x, frame.y, frame.w, frame.h);
  ctx.clip();
  ctx.imageSmoothingEnabled = frame.w < image.naturalWidth;
  ctx.drawImage(image, frame.x, frame.y, frame.w, frame.h);
  const heatScope = options.heatScope || { spots: true, routeId: "" };
  if (options.heat) {
    const heat = ensureHeat(floor, image.naturalWidth / image.naturalHeight, options.heatSize, options.band, heatScope);
    if (heat) ctx.drawImage(heat, frame.x, frame.y, frame.w, frame.h);
  }
  const to = (point) => [frame.x + point.x * frame.w, frame.y + point.y * frame.h];
  const selected = options.selected || null;
  const font = options.font || 12;
  const visibleRoutes = floor.routes.filter((route) => {
    if (route.status !== "ready" || route.points.length < 2) return false;
    if (options.onlyRouteId) return route.id === options.onlyRouteId;
    return false;
  });
  for (const route of visibleRoutes) {
    strokePath(ctx, route.points.map(to), "rgba(255,255,255,0.9)", options.line + 3);
    strokePath(ctx, route.points.map(to), "#17324a", options.line);
    const located = placeSamples(route);
    located.forEach((sample, index) => {
      const at = to(sample);
      const value = metric(sample.reading, options.band);
      const rgb = colorize(value.seen ? value.value : UNSEEN, state.project.thresholds);
      dot(ctx, at[0], at[1], Math.max(3.5, options.marker * 0.55), rgb, true);
      if (options.numberSamples !== false) {
        label(ctx, at[0], at[1] - font - 8, String(index + 1), false, Math.max(11, font * 0.85));
      }
    });
    if (selected?.type === "route" && selected.id === route.id) {
      route.points.forEach((point) => {
        const at = to(point);
        dot(ctx, at[0], at[1], options.marker * 0.45, [23, 50, 74], true);
      });
    }
  }
  if (options.drawing?.floorId === floor.id) {
    const points = options.drawing.points.slice();
    if (options.pointer) points.push(options.pointer);
    if (points.length) {
      strokePath(ctx, points.map(to), "white", options.line + 1, true);
      points.forEach((point, index) => {
        if (options.pointer && index === points.length - 1 && point === options.pointer) return;
        const at = to(point);
        dot(ctx, at[0], at[1], options.marker * 0.75, [255, 255, 255], true);
        label(ctx, at[0], at[1] - font - 4, String(index + 1), false, font);
      });
    }
  }
  for (const spot of floor.spots) {
    const at = to(spot);
    const value = metric(spot.reading, options.band);
    const rgb = colorize(value.seen ? value.value : UNSEEN, state.project.thresholds);
    const active = selected?.type === "spot" && selected.id === spot.id;
    dot(ctx, at[0], at[1], options.marker, rgb, true, active);
    if (options.labels) {
      const text = value.seen ? `${Math.round(value.value)}` : "斷線";
      label(ctx, at[0] + options.marker + 4, at[1] - options.marker - 2, `${spot.name} ${text}`, true, font);
    }
  }
  if (options.draft && (!options.drawing || options.drawing.floorId === floor.id)) {
    const at = to(options.draft);
    dot(ctx, at[0], at[1], options.marker, [255, 255, 255], true);
  }
  ctx.restore();
}

function strokePath(ctx, points, color, width, dashed = false) {
  if (points.length < 2) return;
  ctx.save();
  ctx.strokeStyle = color;
  ctx.lineWidth = width;
  ctx.lineJoin = "round";
  ctx.lineCap = "round";
  if (dashed) ctx.setLineDash([7, 6]);
  ctx.beginPath();
  ctx.moveTo(points[0][0], points[0][1]);
  for (const point of points.slice(1)) ctx.lineTo(point[0], point[1]);
  ctx.stroke();
  ctx.restore();
}

function dot(ctx, x, y, radius, rgb, ring, selected = false) {
  ctx.save();
  ctx.beginPath();
  ctx.fillStyle = cssColor(rgb);
  ctx.arc(x, y, radius, 0, Math.PI * 2);
  ctx.fill();
  ctx.lineWidth = selected ? 3 : 2;
  ctx.strokeStyle = selected ? "#1f9d55" : "rgba(8,12,18,0.85)";
  if (ring) ctx.stroke();
  ctx.restore();
}

function label(ctx, x, y, text, anchorLeft, fontSize = 12) {
  ctx.save();
  ctx.font = `${fontSize}px Microsoft JhengHei UI, Segoe UI`;
  const width = ctx.measureText(text).width + fontSize * 0.8;
  const height = fontSize + 8;
  const left = anchorLeft ? x : x - width / 2;
  ctx.fillStyle = "rgba(255,255,255,0.94)";
  ctx.beginPath();
  ctx.roundRect(left, y - height / 2, width, height, 5);
  ctx.fill();
  ctx.fillStyle = "#172033";
  ctx.textBaseline = "middle";
  ctx.fillText(text, left + fontSize * 0.4, y);
  ctx.restore();
}

function toNorm(sx, sy) {
  const size = imageSize();
  if (!size) return null;
  return [
    (sx - state.camera.x) / (size.w * state.camera.scale),
    (sy - state.camera.y) / (size.h * state.camera.scale),
  ];
}

function toScreen(nx, ny) {
  const size = imageSize();
  return [
    state.camera.x + nx * size.w * state.camera.scale,
    state.camera.y + ny * size.h * state.camera.scale,
  ];
}

function insideImage(point) {
  return point && point[0] >= 0 && point[0] <= 1 && point[1] >= 0 && point[1] <= 1;
}

function hitTest(sx, sy) {
  const floor = currentFloor();
  if (!floor || !imageSize()) return null;
  for (let index = floor.spots.length - 1; index >= 0; index -= 1) {
    const spot = floor.spots[index];
    const [x, y] = toScreen(spot.x, spot.y);
    if (Math.hypot(x - sx, y - sy) <= 14) return { type: "spot", id: spot.id };
  }
  for (const route of floor.routes) {
    if (route.status !== "ready") continue;
    for (let index = 0; index < route.points.length; index += 1) {
      const [x, y] = toScreen(route.points[index].x, route.points[index].y);
      if (Math.hypot(x - sx, y - sy) <= 12) return { type: "vertex", routeId: route.id, index };
    }
  }
  for (const route of floor.routes) {
    if (route.status !== "ready" || route.points.length < 2) continue;
    for (let index = 0; index < route.points.length - 1; index += 1) {
      const a = toScreen(route.points[index].x, route.points[index].y);
      const b = toScreen(route.points[index + 1].x, route.points[index + 1].y);
      if (distanceToSegment(sx, sy, a[0], a[1], b[0], b[1]) <= 8) return { type: "route", id: route.id };
    }
  }
  return null;
}

function distanceToSegment(px, py, x1, y1, x2, y2) {
  const dx = x2 - x1;
  const dy = y2 - y1;
  const length = dx * dx + dy * dy;
  const t = length === 0 ? 0 : clamp(((px - x1) * dx + (py - y1) * dy) / length, 0, 1);
  return Math.hypot(px - (x1 + t * dx), py - (y1 + t * dy));
}

function canvasPoint(event) {
  const rect = $("map").getBoundingClientRect();
  return [event.clientX - rect.left, event.clientY - rect.top];
}

function onPointerDown(event) {
  if (!currentFloor() || !imageSize()) return;
  const tool = state.recording ? "pan" : state.tool;
  const [sx, sy] = canvasPoint(event);
  $("map").setPointerCapture(event.pointerId);
  if (event.button === 1 || event.button === 2 || tool === "pan") {
    const hit = event.button === 0 ? hitTest(sx, sy) : null;
    if (hit?.type === "spot") {
      state.selected = { type: "spot", id: hit.id };
      state.draft = null;
      const spot = currentFloor().spots.find((item) => item.id === hit.id);
      state.drag = { kind: "spot", id: hit.id, moved: false, x: spot.x, y: spot.y };
      renderDetail();
      draw();
      return;
    }
    if (hit?.type === "vertex") {
      state.selected = { type: "route", id: hit.routeId };
      state.drag = { kind: "vertex", routeId: hit.routeId, index: hit.index, moved: false };
      renderDetail();
      draw();
      return;
    }
    if (hit?.type === "route") {
      state.selected = { type: "route", id: hit.id };
      state.drag = { kind: "click", moved: false };
      renderDetail();
      draw();
      return;
    }
    state.drag = {
      kind: "pan",
      moved: false,
      x: sx,
      y: sy,
      camX: state.camera.x,
      camY: state.camera.y,
    };
    return;
  }
  if (tool === "spot" && event.button === 0) {
    const hit = hitTest(sx, sy);
    if (hit?.type === "spot") {
      state.selected = { type: "spot", id: hit.id };
      state.draft = null;
      state.drag = { kind: "spot", id: hit.id, moved: false };
      renderDetail();
      draw();
      return;
    }
    const point = toNorm(sx, sy);
    state.drag = { kind: "draft", moved: false, x: sx, y: sy, nx: point?.[0], ny: point?.[1] };
    return;
  }
  if (tool === "draw" && event.button === 0) {
    ensureDrawing();
    const point = toNorm(sx, sy);
    if (!state.drawing || !insideImage(point)) return;
    state.drawing.points.push({ x: point[0], y: point[1] });
    draw();
    renderDetail();
  }
}

function onPointerMove(event) {
  const [sx, sy] = canvasPoint(event);
  const point = toNorm(sx, sy);
  state.pointer = state.drawing && insideImage(point) ? { x: point[0], y: point[1] } : null;
  const drag = state.drag;
  if (!drag) {
    $("map").style.cursor = state.tool === "pan" ? "grab" : "crosshair";
    if (state.drawing) draw();
    return;
  }
  if (drag.kind === "pan") {
    if (Math.hypot(sx - drag.x, sy - drag.y) > 3) drag.moved = true;
    state.camera.x = drag.camX + (sx - drag.x);
    state.camera.y = drag.camY + (sy - drag.y);
    $("map").style.cursor = "grabbing";
    draw();
    return;
  }
  if (drag.kind === "spot") {
    const spot = currentFloor()?.spots.find((item) => item.id === drag.id);
    const next = toNorm(sx, sy);
    if (spot && next) {
      drag.moved = true;
      spot.x = clamp(next[0], 0, 1);
      spot.y = clamp(next[1], 0, 1);
      draw();
    }
    return;
  }
  if (drag.kind === "vertex") {
    const route = currentFloor()?.routes.find((item) => item.id === drag.routeId);
    const next = toNorm(sx, sy);
    if (route && next) {
      drag.moved = true;
      route.points[drag.index] = { x: clamp(next[0], 0, 1), y: clamp(next[1], 0, 1) };
      draw();
    }
    return;
  }
  if (drag.kind === "draft" && Math.hypot(sx - drag.x, sy - drag.y) > 4) drag.moved = true;
}

function onPointerUp() {
  const drag = state.drag;
  state.drag = null;
  if (!drag) return;
  if (drag.kind === "pan" && !drag.moved) {
    state.selected = null;
    renderDetail();
    renderRecordList();
    draw();
    return;
  }
  if (drag.kind === "draft" && !drag.moved && insideImage([drag.nx, drag.ny])) {
    state.selected = null;
    state.draft = { x: drag.nx, y: drag.ny, name: `定點 ${(currentFloor()?.spots.length || 0) + 1}` };
    renderDetail();
    draw();
    return;
  }
  if ((drag.kind === "spot" || drag.kind === "vertex") && drag.moved) {
    bumpHeat();
    touch();
    draw();
  }
}

function onDoubleClick() {
  if (!state.drawing) return;
  const points = state.drawing.points;
  if (points.length >= 2) {
    const a = points.at(-1);
    const b = points.at(-2);
    if (Math.hypot(a.x - b.x, a.y - b.y) < 0.002) points.pop();
  }
  finishDrawing();
}

function onWheel(event) {
  if (!imageSize()) return;
  event.preventDefault();
  const [sx, sy] = canvasPoint(event);
  const factor = event.deltaY < 0 ? 1.12 : 1 / 1.12;
  const next = clamp(state.camera.scale * factor, state.fitScale * 0.4, state.fitScale * 14);
  const ratio = next / state.camera.scale;
  state.camera.x = sx - (sx - state.camera.x) * ratio;
  state.camera.y = sy - (sy - state.camera.y) * ratio;
  state.camera.scale = next;
  draw();
}

function fit(retry = true) {
  const size = imageSize();
  const rect = $("map").getBoundingClientRect();
  if (!size || rect.width < 20 || rect.height < 20) {
    if (retry && !$("workspace").classList.contains("hidden")) requestAnimationFrame(() => fit(false));
    return;
  }
  const pad = 28;
  const scale = Math.min((rect.width - pad * 2) / size.w, (rect.height - pad * 2) / size.h);
  state.fitScale = scale;
  state.camera.scale = scale;
  state.camera.x = (rect.width - size.w * scale) / 2;
  state.camera.y = (rect.height - size.h * scale) / 2;
  draw();
}

function updateZoom() {
  const ratio = state.fitScale ? state.camera.scale / state.fitScale : 1;
  $("zoomLabel").textContent = `${Math.round(ratio * 100)}%`;
}

function renderFloorList() {
  const root = $("floorList");
  const floors = state.project?.floors || [];
  if (!floors.length) {
    root.innerHTML = "<p class='hint'>還沒有平面圖。</p>";
    return;
  }
  root.innerHTML = floors.map((floor, index) => `
    <div class="floor ${floor.id === state.floorId ? "on" : ""}" data-id="${esc(floor.id)}">
      <input data-field="name" value="${esc(floor.name)}" maxlength="40">
      <div class="floor-actions">
        <button type="button" data-act="up" ${index === 0 ? "disabled" : ""}>↑</button>
        <button type="button" data-act="down" ${index === floors.length - 1 ? "disabled" : ""}>↓</button>
        <button type="button" data-act="delete">✕</button>
      </div>
    </div>
  `).join("");
}

function renderSsidPick() {
  const ssid = state.project?.targetSsid;
  $("ssidPick").textContent = ssid ? `檢測 ${ssid}` : "尚未選擇";
}

function renderSsidList() {
  const root = $("ssidList");
  if (!state.networks.length) {
    root.innerHTML = "<p class='hint'>掃描後點選要檢測的 Wi-Fi。</p>";
    return;
  }
  root.innerHTML = state.networks.map((network) => {
    const bands = ["2.4", "5", "6"].filter((band) => network.bands[band])
      .map((band) => `${band === "2.4" ? "2.4" : band}G ${network.bands[band].rssi}`)
      .join("　");
    const on = network.ssid === state.project?.targetSsid ? "on" : "";
    return `<button type="button" class="ssid ${on}" data-ssid="${esc(network.ssid)}"><b>${esc(network.ssid)}</b><span>${esc(bands)}</span></button>`;
  }).join("");
}

function readingLine(reading) {
  if (!reading) return "尚未檢測";
  const value = metric(reading, "best");
  if (!value.seen) return "斷線";
  const band = value.band === "2.4" ? "2.4G" : `${value.band}G`;
  return `${Math.round(value.value)} dBm · ${band} · ${statusOf(reading, "best").label}`;
}

function renderRecordList() {
  const floor = currentFloor();
  const root = $("recordList");
  if (!floor || (!floor.spots.length && !floor.routes.length)) {
    root.innerHTML = "<p class='hint'>這一層還沒有檢測。</p>";
    return;
  }
  const spots = floor.spots.map((spot) => {
    const status = statusOf(spot.reading, state.band);
    const on = state.selected?.type === "spot" && state.selected.id === spot.id ? "on" : "";
    return `<button type="button" class="rec ${on}" data-kind="spot" data-id="${esc(spot.id)}"><span><i class="dot ${status.key}"></i>${esc(spot.name)}</span><small>${esc(readingLine(spot.reading))}</small></button>`;
  });
  const routes = floor.routes.map((route) => {
    const on = state.selected?.type === "route" && state.selected.id === route.id ? "on" : "";
    const note = route.status === "needs_path" ? "待畫路線" : route.status === "recording" ? "錄製中" : `${route.samples.length} 個樣本`;
    return `<button type="button" class="rec ${on}" data-kind="route" data-id="${esc(route.id)}"><span>${esc(route.name)}</span><small>${note}</small></button>`;
  });
  root.innerHTML = [...spots, ...routes].join("");
}

function bandBox(reading, band, title) {
  const item = reading?.bands?.[band];
  if (!item) return `<div class="band-box"><span>${title}</span><strong>沒有掃到</strong></div>`;
  const mac = item.bssid ? esc(item.bssid) : "—";
  return `<div class="band-box"><span>${title}</span><strong class="dbm">${item.rssi} dBm</strong><small class="muted">CH ${esc(item.channel)} · ${esc(item.phy)}</small><small class="mac">BSSID ${mac}</small></div>`;
}

function renderDetail() {
  const root = $("detail");
  const floor = currentFloor();
  if (!state.project) {
    root.innerHTML = "";
    return;
  }
  if (state.recording) {
    root.innerHTML = `
      <div class="live-card">
        <div class="kicker">錄製中，請帶著電腦走動</div>
        <div class="live-time" id="liveTime">${formatDuration(Date.now() - state.recording.started)}</div>
        <div class="live-grid">
          <div><span>2.4G</span><strong id="live24">—</strong></div>
          <div><span>5G</span><strong id="live5">—</strong></div>
        </div>
        <div id="liveCount">已記錄 ${recordingRoute()?.samples.length || 0} 次</div>
        <div class="actions">
          <button id="btnStop" class="danger" type="button">停止並畫路線</button>
          <button id="btnRerecordLive" class="ghost" type="button">重錄</button>
        </div>
      </div>`;
    $("btnStop").onclick = stopRecord;
    $("btnRerecordLive").onclick = () => rerecordRoute(recordingRoute());
    refreshLive();
    return;
  }
  if (state.drawing) {
    root.innerHTML = `
      <div class="detail-card">
        <div class="kicker">把剛才走的路畫回平面圖</div>
        <p class="hint">沿著實際走過的路線，在轉彎處點一下。至少兩點。雙擊或 Enter 結束。線畫錯按「取消重畫」；訊號要重走按「重錄」。</p>
        <strong>已點 ${state.drawing.points.length} 個轉彎</strong>
        <div class="actions">
          <button id="btnFinish" class="primary" type="button">完成路線</button>
          <button id="btnUndoPoint" class="ghost" type="button">退回一點</button>
          <button id="btnClearDraw" class="ghost" type="button">取消重畫</button>
          <button id="btnRerecordDraw" class="ghost" type="button">重錄</button>
        </div>
      </div>`;
    $("btnFinish").onclick = finishDrawing;
    $("btnUndoPoint").onclick = () => {
      state.drawing.points.pop();
      draw();
      renderDetail();
    };
    $("btnClearDraw").onclick = () => {
      state.drawing.points = [];
      state.pointer = null;
      draw();
      renderDetail();
    };
    $("btnRerecordDraw").onclick = () => {
      const route = floor?.routes.find((item) => item.id === state.drawing.routeId);
      rerecordRoute(route);
    };
    return;
  }
  if (state.draft) {
    root.innerHTML = `
      <div class="detail-card">
        <div class="kicker">新的定點</div>
        <label>名稱<input id="draftName" type="text" maxlength="40" value="${esc(state.draft.name || "")}"></label>
        <p class="hint">站在這個位置不要移動，再按偵測。掃描大約需要數秒。</p>
        <div class="actions">
          <button id="btnDetect" class="primary" type="button" ${state.scanning ? "disabled" : ""}>${state.scanning ? "掃描中…" : "偵測此點"}</button>
          <button id="btnDraftCancel" class="ghost" type="button">取消</button>
        </div>
      </div>`;
    $("btnDetect").onclick = detectDraft;
    $("btnDraftCancel").onclick = () => {
      state.draft = null;
      renderDetail();
      draw();
    };
    return;
  }
  const spot = floor?.spots.find((item) => item.id === state.selected?.id && state.selected?.type === "spot");
  if (spot) {
    const status = statusOf(spot.reading, "best");
    const best = metric(spot.reading, "best");
    const latency = spot.reading?.latency;
    const adoptedMac = spot.reading?.best?.bssid ? esc(spot.reading.best.bssid) : "—";
    const band6 = spot.reading?.bands?.["6"] ? bandBox(spot.reading, "6", "6G") : "";
    root.innerHTML = `
      <div class="detail-card">
        <label>定點名稱<input id="spotName" type="text" maxlength="40" value="${esc(spot.name)}"></label>
        <div class="pill"><i class="dot ${status.key}"></i>${status.label}${best.seen ? ` · ${Math.round(best.value)} dBm` : ""}</div>
        ${best.seen ? `<p class="mac-line">${spot.reading?.roam === "connected" ? "目前連線" : "聽得較強"} ${best.band === "2.4" ? "2.4G" : best.band === "?" ? "" : `${esc(best.band)}G`} · BSSID ${adoptedMac}</p>` : ""}
        <div class="live-grid">${bandBox(spot.reading, "2.4", "2.4G")}${bandBox(spot.reading, "5", "5G")}${band6}</div>
        <p class="hint">${esc(_clock(spot.reading?.time))}　${latency?.avgMs != null ? `延遲 ${latency.avgMs} ms` : "尚未測試延遲"}</p>
        <div class="actions">
          <button id="btnRemeasure" class="primary" type="button">重測此點</button>
          <button id="btnPing" class="ghost" type="button">測試延遲</button>
          <button id="btnDeleteSpot" class="ghost" type="button">刪除</button>
        </div>
      </div>`;
    $("spotName").onchange = () => {
      spot.name = $("spotName").value.trim() || spot.name;
      touch();
      renderRecordList();
      draw();
    };
    $("btnRemeasure").onclick = () => remeasure(spot);
    $("btnPing").onclick = () => testLatency(spot);
    $("btnDeleteSpot").onclick = () => removeSpot(spot.id);
    return;
  }
  const route = floor?.routes.find((item) => item.id === state.selected?.id && state.selected?.type === "route");
  if (route) {
    root.innerHTML = `
      <div class="detail-card">
        <label>路線名稱<input id="routeName" type="text" maxlength="40" value="${esc(route.name)}"></label>
        <p class="hint">${esc(routeSummary(route))}</p>
        <div class="actions">
          ${route.status === "needs_path" ? '<button id="btnDrawRoute" class="primary" type="button">在圖上畫路線</button>' : '<button id="btnRedraw" class="ghost" type="button">重畫路線</button>'}
          <button id="btnRerecord" class="ghost" type="button">重錄</button>
          <button id="btnDeleteRoute" class="ghost" type="button">刪除</button>
        </div>
      </div>`;
    $("routeName").onchange = () => {
      route.name = $("routeName").value.trim() || route.name;
      touch();
      renderRecordList();
    };
    $("btnDrawRoute")?.addEventListener("click", () => startDrawing(route));
    $("btnRedraw")?.addEventListener("click", () => {
      route.points = [];
      route.status = "needs_path";
      startDrawing(route);
      bumpHeat();
      touch();
    });
    $("btnRerecord")?.addEventListener("click", () => rerecordRoute(route));
    $("btnDeleteRoute").onclick = () => removeRoute(route.id);
    return;
  }
  root.innerHTML = `
    <div class="detail-card">
      <div class="kicker">兩種檢測</div>
      <p class="hint">定點：選「定點」，在圖上點位置，再按偵測。可放很多點。</p>
      <p class="hint">路線：按「開始錄製」走一段路，停止後把怎麼走畫回圖上。一次只顯示一條路線，點選路線才會看到編號。</p>
      <p class="hint">合併圖採用 2.4G 與 5G 裡較強的那個，用來表示這裡開視訊較可能得到的品質。</p>
    </div>`;
}

function routeSummary(route) {
  if (route.status === "needs_path") return `已錄 ${route.samples.length} 次，尚未畫到圖上。`;
  const values = route.samples.map((sample) => metric(sample.reading, "best").value).filter((value) => value != null);
  if (!values.length) return "這條路線沒有掃到指定的 Wi-Fi。";
  const avg = Math.round(values.reduce((sum, value) => sum + value, 0) / values.length);
  return `${route.samples.length} 個樣本 · 最弱 ${Math.min(...values)} · 平均 ${avg} · 最強 ${Math.max(...values)} dBm`;
}

function recordingRoute() {
  if (!state.recording) return null;
  const floor = state.project?.floors.find((item) => item.id === state.recording.floorId);
  return floor?.routes.find((route) => route.id === state.recording.routeId) || null;
}

function refreshLive() {
  const route = recordingRoute();
  const latest = route?.samples.at(-1)?.reading;
  const text24 = latest?.bands?.["2.4"] ? `${latest.bands["2.4"].rssi} dBm` : "沒有掃到";
  const text5 = latest?.bands?.["5"] ? `${latest.bands["5"].rssi} dBm` : "沒有掃到";
  if ($("live24")) $("live24").textContent = text24;
  if ($("live5")) $("live5").textContent = text5;
  if ($("liveCount")) $("liveCount").textContent = `已記錄 ${route?.samples.length || 0} 次`;
  if ($("bannerRead")) $("bannerRead").textContent = `2.4G ${text24}　5G ${text5}`;
}

function formatDuration(ms) {
  const total = Math.max(0, Math.floor(ms / 1000));
  const minutes = String(Math.floor(total / 60)).padStart(2, "0");
  const seconds = String(total % 60).padStart(2, "0");
  return `${minutes}:${seconds}`;
}

function _clock(value) {
  if (!value) return "";
  return value.replace("T", " ").slice(0, 19);
}

function updateLegend() {
  const thresholds = state.project?.thresholds || { green: -67, red: -80 };
  $("mapLegend").innerHTML = `
    <span><i class="dot good"></i><b>優良</b> ≥ ${thresholds.green}</span>
    <span><i class="dot mid"></i><b>勉強</b></span>
    <span><i class="dot poor"></i><b>不足</b> &lt; ${thresholds.red}</span>
    <span><i class="dot down"></i><b>斷線</b></span>`;
}

function updateGradient() {
  if (!state.project) return;
  const colors = [];
  for (let index = 0; index <= 18; index += 1) {
    const value = -48 + ((UNSEEN + 48) * index) / 18;
    const rgb = colorize(value, state.project.thresholds);
    colors.push(`rgb(${rgb[0]}, ${rgb[1]}, ${rgb[2]})`);
  }
  $("gradient").style.background = `linear-gradient(90deg, ${colors.join(",")})`;
}

function updateRadiusWord() {
  const value = Number(state.project?.heatRadius || 0.13);
  $("radiusWord").textContent = value < 0.14 ? "窄" : value > 0.3 ? "寬" : "中";
}

function updateStatus() {
  let text = "拖曳平移、滾輪縮放。點一下可選取測點或路線。";
  if (!currentFloor()) text = "先匯入平面圖。PNG 與 JPG 都可以，一次可選很多張。";
  else if (state.recording) text = "錄製中。沿著要檢查的路走動，走完按停止，再把路線畫到圖上。";
  else if (state.drawing) text = "在轉彎處點一下。雙擊或 Enter 結束。畫錯按「取消重畫」，要重走按「重錄」。";
  else if (state.selected?.type === "route") text = "這張圖只顯示目前選取的路線，編號對應報告裡的每一段。";
  if (state.band === "2.4") text = `目前只畫 2.4G。${text}`;
  else if (state.band === "5") text = `目前只畫 5G。${text}`;
  else if (state.tool === "spot") text = "在要測的位置點一下，然後按「偵測此點」。檢測時請站著不要移動。";
  const wifi = state.wifi?.ok ? `${state.wifi.interface} · ${state.wifi.state}` : (state.wifi?.error || "");
  $("statusBar").textContent = wifi ? `${text}　${wifi}` : text;
}

function setTool(tool) {
  if (tool === "draw") {
    const pending = currentFloor()?.routes.find((route) => route.status === "needs_path");
    if (!pending && !state.drawing) {
      toast("請先錄製一段路線，再把它畫到圖上。");
      return;
    }
    if (pending && !state.drawing) startDrawing(pending);
    return;
  }
  if (state.drawing) {
    toast("請先完成路線，或按 Esc 先離開畫線。");
    return;
  }
  state.tool = tool;
  for (const button of $("tools").querySelectorAll("button")) {
    button.classList.toggle("on", button.dataset.tool === tool);
  }
  updateStatus();
}

function setBand(band) {
  state.band = band;
  for (const button of $("bands").querySelectorAll("button")) {
    button.classList.toggle("on", button.dataset.band === band);
  }
  renderRecordList();
  draw();
}

function commitThresholds() {
  if (!state.project || state.filling) return;
  let green = clamp(Number($("thGreen").value) || -67, -85, -40);
  let red = clamp(Number($("thRed").value) || -80, -95, green - 1);
  green = Math.round(green);
  red = Math.round(red);
  state.project.thresholds = { green, red };
  $("thGreen").value = green;
  $("thRed").value = red;
  updateGradient();
  updateLegend();
  renderDetail();
  renderRecordList();
  draw();
  touch();
}

async function scanNetworks() {
  $("btnScan").disabled = true;
  $("btnScan").textContent = "掃描中…";
  try {
    const data = await api("/api/wifi/networks", { method: "POST", body: {} });
    state.networks = data.networks || [];
    state.wifi = { ok: true, interface: data.interface, state: data.state };
    renderSsidList();
    updateStatus();
    toast(state.networks.length ? `掃到 ${state.networks.length} 個 Wi-Fi，請點選要檢測的名稱。` : "沒有掃到 Wi-Fi。");
  } catch (error) {
    toast(error.message);
  } finally {
    $("btnScan").disabled = false;
    $("btnScan").textContent = "掃描附近網路";
  }
}

function chooseSsid(ssid) {
  if (!state.project || state.project.targetSsid === ssid) return;
  const had = state.project.targetSsid && hasReadings();
  state.project.targetSsid = ssid;
  renderSsidPick();
  renderSsidList();
  touch();
  if (had) toast("之後的新檢測會改測這個 Wi-Fi。已經測過的點不會自動重測。");
}

function hasReadings() {
  return state.project.floors.some((floor) => floor.spots.length || floor.routes.some((route) => route.samples.length));
}

async function detectDraft() {
  if (!state.draft || !currentFloor()) return;
  if (!state.project.targetSsid) return toast("請先在左側選擇要檢測的 Wi-Fi。");
  const name = $("draftName")?.value.trim() || state.draft.name || "定點";
  state.draft.name = name;
  state.scanning = true;
  renderDetail();
  try {
    const reading = await api("/api/wifi/measure", { method: "POST", body: { ssid: state.project.targetSsid } });
    const floor = currentFloor();
    const spot = { id: uid(), name, x: state.draft.x, y: state.draft.y, reading };
    floor.spots.push(spot);
    state.draft = null;
    state.selected = { type: "spot", id: spot.id };
    bumpHeat();
    touch();
    const status = statusOf(reading, "best");
    toast(status.key === "down" ? "這個位置掃不到指定的 Wi-Fi，已標成斷線。" : `${name}：${readingLine(reading)}`);
  } catch (error) {
    toast(error.message);
  } finally {
    state.scanning = false;
    renderDetail();
    renderRecordList();
    draw();
  }
}

async function remeasure(spot) {
  if (!state.project.targetSsid) return toast("請先選擇要檢測的 Wi-Fi。");
  state.scanning = true;
  renderDetail();
  try {
    spot.reading = await api("/api/wifi/measure", { method: "POST", body: { ssid: state.project.targetSsid } });
    bumpHeat();
    touch();
    toast(`${spot.name}：${readingLine(spot.reading)}`);
  } catch (error) {
    toast(error.message);
  } finally {
    state.scanning = false;
    renderDetail();
    renderRecordList();
    draw();
  }
}

async function testLatency(spot) {
  try {
    const result = await api("/api/wifi/ping", { method: "POST", body: {} });
    spot.reading = spot.reading || {};
    spot.reading.latency = result;
    touch();
    renderDetail();
    if (result.connectedSsid && result.connectedSsid !== state.project.targetSsid) {
      toast(`延遲 ${result.avgMs ?? "—"} ms。電腦目前連的是另一個 Wi-Fi，數值只供參考。`);
    } else if (result.avgMs == null) {
      toast("沒有得到回應。");
    } else {
      toast(`到閘道的延遲約 ${result.avgMs} ms。`);
    }
  } catch (error) {
    toast(error.message);
  }
}

async function removeSpot(id) {
  if (!(await confirmBox("刪除這個定點？"))) return;
  const floor = currentFloor();
  floor.spots = floor.spots.filter((spot) => spot.id !== id);
  state.selected = null;
  bumpHeat();
  touch();
  renderDetail();
  renderRecordList();
  draw();
}

async function removeRoute(id) {
  if (!(await confirmBox("刪除這條路線與沿路的檢測？"))) return;
  const floor = currentFloor();
  floor.routes = floor.routes.filter((route) => route.id !== id);
  state.selected = null;
  bumpHeat();
  touch();
  renderDetail();
  renderRecordList();
  draw();
}

function armRecording(route, floor) {
  state.recordGen += 1;
  route.status = "recording";
  state.drawing = null;
  state.pointer = null;
  state.tool = "pan";
  for (const button of $("tools").querySelectorAll("button")) {
    button.classList.toggle("on", button.dataset.tool === "pan");
  }
  state.floorId = floor.id;
  state.recording = { routeId: route.id, floorId: floor.id, started: Date.now(), gen: state.recordGen };
  state.selected = { type: "route", id: route.id };
  $("btnRecord").textContent = "停止並畫路線";
  $("btnRecord").classList.remove("primary");
  $("btnRecord").classList.add("danger");
  $("recordBanner").classList.remove("hidden");
  touch();
  renderDetail();
  renderRecordList();
  updateStatus();
  draw();
  recordLoop(state.recordGen, route.id, floor.id);
}

async function rerecordRoute(route) {
  const floor = currentFloor();
  if (!floor || !route) return;
  if (!state.project.targetSsid) return toast("請先選擇要檢測的 Wi-Fi。");
  const ok = await confirmBox("清掉這條路線已錄的訊號和畫好的線，重新走一遍？", "重錄");
  if (!ok) return;
  state.recording = null;
  state.recordGen += 1;
  route.samples = [];
  route.points = [];
  armRecording(route, floor);
  toast("已清空這條路線，請重新走一遍。");
}

async function toggleRecord() {
  if (state.recording) {
    stopRecord();
    return;
  }
  const floor = currentFloor();
  if (!floor) return toast("請先匯入平面圖。");
  if (!state.project.targetSsid) return toast("請先選擇要檢測的 Wi-Fi。");
  if (state.drawing) return toast("請先完成正在畫的路線，或按重錄。");
  const route = {
    id: uid(),
    name: `路線 ${floor.routes.length + 1}`,
    status: "recording",
    points: [],
    samples: [],
  };
  floor.routes.push(route);
  armRecording(route, floor);
}

async function recordLoop(gen, routeId, floorId) {
  const startedAt = state.recording?.started || Date.now();
  let slot = 0;
  while (state.recording && state.recordGen === gen) {
    const interval = Math.max(1000, Number(state.project.sampleIntervalMs) || 2000);
    const target = startedAt + slot * interval;
    const delay = target - Date.now();
    if (delay > 0) await new Promise((resolve) => setTimeout(resolve, delay));
    if (!state.recording || state.recordGen !== gen) return;
    try {
      const reading = await api("/api/wifi/measure", {
        method: "POST",
        body: { ssid: state.project.targetSsid, quick: true },
      });
      if (!state.recording || state.recordGen !== gen) return;
      const floor = state.project.floors.find((item) => item.id === floorId);
      const route = floor?.routes.find((item) => item.id === routeId);
      if (!route || route.status !== "recording") return;
      route.samples.push({ t: Date.now() / 1000, reading });
      touch();
      refreshLive();
      renderRecordList();
    } catch (error) {
      if (state.recordGen !== gen) return;
      toast(error.message);
    }
    slot += 1;
  }
}

function stopRecord() {
  const recording = state.recording;
  state.recording = null;
  state.recordGen += 1;
  $("recordBanner").classList.add("hidden");
  $("btnRecord").textContent = "開始錄製";
  $("btnRecord").classList.remove("danger");
  $("btnRecord").classList.add("primary");
  if (!recording) return;
  const floor = state.project.floors.find((item) => item.id === recording.floorId);
  const route = floor?.routes.find((item) => item.id === recording.routeId);
  if (!route || route.samples.length === 0) {
    if (floor && route) floor.routes = floor.routes.filter((item) => item.id !== route.id);
    toast("這次沒有錄到訊號。");
    state.selected = null;
  } else {
    route.status = "needs_path";
    state.floorId = floor.id;
    startDrawing(route);
    toast("請在平面圖上畫出剛才走的路線。");
  }
  touch();
  renderDetail();
  renderRecordList();
  updateStatus();
  draw();
}

function ensureDrawing() {
  if (state.drawing) return;
  const pending = currentFloor()?.routes.find((route) => route.status === "needs_path");
  if (pending) startDrawing(pending);
}

function startDrawing(route) {
  state.tool = "draw";
  state.drawing = { routeId: route.id, floorId: currentFloor().id, points: [] };
  state.selected = { type: "route", id: route.id };
  for (const button of $("tools").querySelectorAll("button")) {
    button.classList.toggle("on", button.dataset.tool === "draw");
  }
  renderDetail();
  updateStatus();
  draw();
}

function finishDrawing() {
  const session = state.drawing;
  if (!session || session.points.length < 2) {
    toast("至少點出起點和終點。");
    return;
  }
  const floor = state.project.floors.find((item) => item.id === session.floorId);
  const route = floor?.routes.find((item) => item.id === session.routeId);
  if (route) {
    route.points = session.points.map((point) => ({ x: point.x, y: point.y }));
    route.status = "ready";
  }
  state.drawing = null;
  state.pointer = null;
  state.tool = "pan";
  setTool("pan");
  state.selected = route ? { type: "route", id: route.id } : null;
  bumpHeat();
  touch();
  renderDetail();
  renderRecordList();
  updateStatus();
  draw();
}

function moveFloor(id, direction) {
  const floors = state.project.floors;
  const index = floors.findIndex((floor) => floor.id === id);
  const next = index + direction;
  if (index < 0 || next < 0 || next >= floors.length) return;
  const [item] = floors.splice(index, 1);
  floors.splice(next, 0, item);
  touch();
  renderFloorList();
}

async function deleteFloor(id) {
  if (!(await confirmBox("刪除這張平面圖與上面的檢測？"))) return;
  await flushSave().catch(() => {});
  const project = await api(`/api/projects/${state.project.id}/floors/${id}`, { method: "DELETE" });
  state.project = project;
  if (state.floorId === id) state.floorId = project.floors[0]?.id || null;
  state.selected = null;
  state.editGen += 1;
  state.dirty = false;
  renderFloorList();
  renderDetail();
  renderRecordList();
  await loadCurrentImage();
  updateSaveLabel();
}

async function uploadFloors(fileList) {
  if (!state.project || !fileList?.length) return;
  try {
    await flushSave();
  } catch {
    return;
  }
  const form = new FormData();
  for (const file of fileList) form.append("files", file);
  $("btnUpload").disabled = true;
  try {
    const project = await api(`/api/projects/${state.project.id}/floors`, { method: "POST", body: form });
    state.project = project;
    state.floorId = project.floors.at(-1).id;
    state.editGen += 1;
    state.dirty = false;
    fillForm();
    renderFloorList();
    renderDetail();
    renderRecordList();
    await loadCurrentImage();
    updateSaveLabel();
    toast(`已匯入 ${fileList.length} 張平面圖。`);
  } catch (error) {
    toast(error.message);
  } finally {
    $("btnUpload").disabled = false;
    $("fileFloors").value = "";
  }
}

function showModal(html, setup) {
  const root = $("modal");
  root.innerHTML = `<div class="dialog">${html}</div>`;
  root.classList.remove("hidden");
  state.modal = true;
  root.onclick = (event) => {
    if (event.target === root) closeModal();
  };
  setup?.();
}

function closeModal() {
  $("modal").classList.add("hidden");
  $("modal").innerHTML = "";
  state.modal = false;
}

function confirmBox(message, okLabel = "刪除") {
  return new Promise((resolve) => {
    showModal(
      `<h3>請確認</h3><p>${esc(message)}</p><div class="modal-actions"><button id="modalCancel" class="ghost" type="button">取消</button><button id="modalOk" class="danger" type="button">${esc(okLabel)}</button></div>`,
      () => {
        $("modalCancel").onclick = () => { closeModal(); resolve(false); };
        $("modalOk").onclick = () => { closeModal(); resolve(true); };
      },
    );
  });
}

function openNew() {
  showModal(`
    <h3>新的場勘</h3>
    <label>場所名稱<input id="newSite" type="text" maxlength="80" placeholder="例如 3 樓辦公室"></label>
    <label>地址<input id="newAddress" type="text" maxlength="160"></label>
    <div class="split">
      <label>調查人<input id="newSurveyor" type="text" maxlength="40"></label>
      <label>日期<input id="newDate" type="date"></label>
    </div>
    <div class="modal-actions">
      <button id="modalCancel" class="ghost" type="button">取消</button>
      <button id="modalOk" class="primary" type="button">建立</button>
    </div>`, () => {
    $("newDate").valueAsDate = new Date();
    $("newSite").focus();
    $("modalCancel").onclick = closeModal;
    $("modalOk").onclick = async () => {
      try {
        if (state.project) await flushSave().catch(() => {});
        const project = await api("/api/projects", {
          method: "POST",
          body: {
            siteName: $("newSite").value,
            address: $("newAddress").value,
            surveyor: $("newSurveyor").value,
            date: $("newDate").value,
          },
        });
        closeModal();
        await openProject(project.id);
      } catch (error) {
        toast(error.message);
      }
    };
  });
}

async function openList() {
  const projects = await api("/api/projects");
  if (!projects.length) {
    toast("還沒有存過的場勘。");
    return;
  }
  showModal(`
    <h3>開啟場勘</h3>
    <div id="projectChoices" class="floor-list"></div>
    <div class="modal-actions"><button id="modalCancel" class="ghost" type="button">關閉</button></div>`, () => {
    $("projectChoices").innerHTML = projects.map((project) => `
      <div class="project-row">
        <button type="button" class="ssid" data-open="${esc(project.id)}"><b>${esc(project.siteName)}</b><span>${esc(project.date || "")} · ${project.floors} 張圖</span></button>
        <button type="button" class="icon-btn" data-remove="${esc(project.id)}" title="刪除專案">✕</button>
      </div>`).join("");
    $("modalCancel").onclick = closeModal;
    $("projectChoices").onclick = async (event) => {
      const open = event.target.closest("[data-open]");
      const remove = event.target.closest("[data-remove]");
      if (remove) {
        if (!(await confirmBox("刪除整份場勘？圖與檢測都會拿掉。"))) return;
        await api(`/api/projects/${remove.dataset.remove}`, { method: "DELETE" });
        if (state.project?.id === remove.dataset.remove) {
          state.project = null;
          showEmpty();
        }
        closeModal();
        toast("已刪除。");
        return;
      }
      if (open) {
        closeModal();
        try {
          if (state.project) await flushSave().catch(() => {});
          await openProject(open.dataset.open);
        } catch (error) {
          toast(error.message);
        }
      }
    };
  });
}

function runningInDesktop() {
  return Boolean(window.chrome && window.chrome.webview) || Boolean(window.pywebview);
}

function desktopHost() {
  const ready = () => {
    const api = window.pywebview && window.pywebview.api;
    if (api && typeof api.choose_pdf_path === "function") return api;
    return null;
  };
  const existing = ready();
  if (existing || !runningInDesktop()) return Promise.resolve(existing);
  return new Promise((resolve) => {
    const finish = () => {
      window.removeEventListener("pywebviewready", onReady);
      resolve(ready());
    };
    const timer = setTimeout(finish, 4000);
    function onReady() {
      clearTimeout(timer);
      finish();
    }
    window.addEventListener("pywebviewready", onReady, { once: true });
  });
}

function chosenPath(value) {
  if (Array.isArray(value)) return String(value[0] || "").trim();
  return String(value || "").trim();
}

function suggestedPdfName() {
  const site = String(state.project?.siteName || "").trim() || "場勘";
  const date = String(state.project?.date || "").trim() || "報告";
  let name = `無線場勘-${site}-${date}.pdf`;
  name = name.replace(/[<>:"/\\|?*\u0000-\u001f]/g, "_");
  if (!name.toLowerCase().endsWith(".pdf")) name += ".pdf";
  return name || "無線場勘.pdf";
}

async function savePdfInBrowser(blob, filename) {
  if (typeof window.showSaveFilePicker === "function") {
    try {
      const handle = await window.showSaveFilePicker({
        suggestedName: filename,
        startIn: "downloads",
        types: [{ description: "PDF", accept: { "application/pdf": [".pdf"] } }],
      });
      const writable = await handle.createWritable();
      await writable.write(blob);
      await writable.close();
      return handle.name || filename;
    } catch (error) {
      if (error && error.name === "AbortError") return "";
    }
  }
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.style.display = "none";
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 2000);
  return filename;
}

async function exportPdf() {
  if (!state.project) return;
  if (state.recording) return toast("請先停止錄製。");
  try {
    await flushSave();
  } catch {
    return;
  }
  const button = $("btnPdf");
  const host = await desktopHost();
  if (runningInDesktop() && !host) {
    toast("無法開啟儲存對話框。");
    return;
  }
  let savePath = "";
  if (host) {
    button.disabled = true;
    try {
      savePath = chosenPath(await host.choose_pdf_path(suggestedPdfName()));
    } catch (error) {
      button.disabled = false;
      toast(error.message || "無法開啟儲存對話框。");
      return;
    }
    if (!savePath) {
      button.disabled = false;
      return;
    }
  }
  button.disabled = true;
  button.textContent = "製作中…";
  try {
    const floors = [];
    for (const floor of state.project.floors) {
      const overview = await renderBandImages(floor, "");
      const routes = [];
      for (const route of floor.routes) {
        if (route.status !== "ready" || route.points.length < 2) continue;
        const pictures = await renderBandImages(floor, route.id);
        routes.push({ routeId: route.id, image: pictures.image, images: pictures.images });
      }
      if (overview.image || routes.length) {
        floors.push({ floorId: floor.id, image: overview.image, images: overview.images, routes });
      }
    }
    if (host) {
      const saved = await api(`/api/projects/${state.project.id}/report`, {
        method: "POST",
        body: { floors, savePath },
      });
      toast(`PDF 已儲存：${saved?.path || savePath}`, 8000);
      return;
    }
    const blob = await api(`/api/projects/${state.project.id}/report`, {
      method: "POST",
      body: { floors },
    });
    const savedName = await savePdfInBrowser(blob, suggestedPdfName());
    if (!savedName) return;
    toast(`PDF 已儲存：${savedName}`, 8000);
  } catch (error) {
    if (error && error.name === "AbortError") return;
    toast(error.message);
  } finally {
    button.disabled = false;
    button.textContent = "匯出 PDF";
  }
}

function floorHasBand(floor, band) {
  const readings = [];
  for (const spot of floor.spots) if (spot.reading) readings.push(spot.reading);
  for (const route of floor.routes) {
    for (const sample of route.samples || []) if (sample.reading) readings.push(sample.reading);
  }
  return readings.some((reading) => reading.bands?.[band]);
}

async function renderBandImages(floor, routeId) {
  const split = floorHasBand(floor, "2.4") && floorHasBand(floor, "5");
  const bands = split ? ["2.4", "5"] : ["best"];
  const images = {};
  for (const band of bands) {
    images[band] = await renderExport(floor, { routeId, band });
  }
  return { images, image: images.best || images["5"] || images["2.4"] || "" };
}

async function renderExport(floor, scope) {
  const image = await loadFloorImage(floor);
  const width = 1500;
  const mapHeight = Math.round(width * image.naturalHeight / image.naturalWidth);
  const legendHeight = 54;
  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = mapHeight + legendHeight;
  const ctx = canvas.getContext("2d");
  ctx.fillStyle = "#ffffff";
  ctx.fillRect(0, 0, canvas.width, canvas.height);
  const previous = state.heatCache;
  const routeId = scope?.routeId || "";
  paintFloor(ctx, floor, image, { x: 0, y: 0, w: width, h: mapHeight }, {
    band: scope?.band || "best",
    heat: true,
    heatSize: 720,
    heatScope: routeId ? { spots: false, routeId } : { spots: true, routeId: "" },
    labels: !routeId,
    marker: Math.max(8, width / 170),
    line: Math.max(2, width / 520),
    font: 22,
    selected: null,
    onlyRouteId: routeId,
    numberSamples: Boolean(routeId),
  });
  state.heatCache = previous;
  drawExportLegend(ctx, width, mapHeight, legendHeight);
  return canvas.toDataURL("image/jpeg", 0.9);
}

function loadFloorImage(floor) {
  return new Promise((resolve, reject) => {
    const image = new Image();
    image.onload = () => resolve(image);
    image.onerror = () => reject(new Error("平面圖載入失敗"));
    image.src = `/api/projects/${state.project.id}/floors/${floor.id}/image?v=${encodeURIComponent(floor.file)}`;
  });
}

function drawExportLegend(ctx, width, top, height) {
  const thresholds = state.project.thresholds;
  const items = [
    [colorize(-50, thresholds), `優良 ≥ ${thresholds.green} dBm`],
    [colorize((thresholds.green + thresholds.red) / 2, thresholds), "勉強"],
    [colorize(thresholds.red - 4, thresholds), `不足 < ${thresholds.red} dBm`],
    [[17, 20, 24], "斷線"],
  ];
  ctx.save();
  ctx.fillStyle = "#f7f8f6";
  ctx.fillRect(0, top, width, height);
  ctx.font = "18px Microsoft JhengHei UI, Segoe UI";
  ctx.textBaseline = "middle";
  let x = 18;
  for (const [rgb, text] of items) {
    ctx.fillStyle = cssColor(rgb);
    ctx.fillRect(x, top + height / 2 - 8, 16, 16);
    ctx.fillStyle = "#1c2430";
    ctx.fillText(text, x + 22, top + height / 2);
    x += ctx.measureText(text).width + 54;
  }
  ctx.restore();
}

function bind() {
  $("btnNew").onclick = openNew;
  $("btnEmptyNew").onclick = openNew;
  $("btnOpen").onclick = () => openList().catch((error) => toast(error.message));
  $("btnEmptyOpen").onclick = () => openList().catch((error) => toast(error.message));
  $("btnSave").onclick = () => flushSave().then(() => toast("已儲存。")).catch(() => {});
  $("btnPdf").onclick = exportPdf;
  $("btnScan").onclick = scanNetworks;
  $("btnUpload").onclick = () => $("fileFloors").click();
  $("fileFloors").onchange = () => uploadFloors($("fileFloors").files);
  $("btnRecord").onclick = toggleRecord;
  $("btnBannerStop").onclick = stopRecord;
  $("btnFit").onclick = fit;
  $("showHeat").onchange = draw;
  $("tools").onclick = (event) => {
    const button = event.target.closest("[data-tool]");
    if (button) setTool(button.dataset.tool);
  };
  $("bands").onclick = (event) => {
    const button = event.target.closest("[data-band]");
    if (button) setBand(button.dataset.band);
  };
  for (const id of ["siteName", "address", "surveyor", "date"]) {
    $(id).addEventListener("input", () => {
      if (state.filling || !state.project) return;
      state.project[id] = $(id).value;
      if (id === "siteName") $("projectTitle").textContent = state.project.siteName || "未命名場所";
      touch();
    });
  }
  $("thGreen").addEventListener("change", commitThresholds);
  $("thRed").addEventListener("change", commitThresholds);
  $("heatRadius").addEventListener("input", () => {
    if (!state.project || state.filling) return;
    state.project.heatRadius = Number($("heatRadius").value);
    updateRadiusWord();
    draw();
    touch();
  });
  $("interval").addEventListener("change", () => {
    if (!state.project || state.filling) return;
    state.project.sampleIntervalMs = Number($("interval").value);
    touch();
  });
  $("floorList").onclick = (event) => {
    const row = event.target.closest("[data-id]");
    if (!row) return;
    const action = event.target.closest("[data-act]");
    if (action?.dataset.act === "up") return moveFloor(row.dataset.id, -1);
    if (action?.dataset.act === "down") return moveFloor(row.dataset.id, 1);
    if (action?.dataset.act === "delete") return deleteFloor(row.dataset.id).catch((error) => toast(error.message));
    selectFloor(row.dataset.id, Boolean(event.target.closest("input")));
  };
  $("floorList").onchange = (event) => {
    const row = event.target.closest("[data-id]");
    const floor = state.project?.floors.find((item) => item.id === row?.dataset.id);
    if (!floor || event.target.dataset.field !== "name") return;
    floor.name = event.target.value.trim() || floor.name;
    touch();
  };
  $("ssidList").onclick = (event) => {
    const button = event.target.closest("[data-ssid]");
    if (button) chooseSsid(button.dataset.ssid);
  };
  $("recordList").onclick = (event) => {
    const button = event.target.closest("[data-kind]");
    if (!button) return;
    state.draft = null;
    state.selected = { type: button.dataset.kind, id: button.dataset.id };
    const floor = currentFloor();
    if (button.dataset.kind === "spot") {
      const spot = floor.spots.find((item) => item.id === button.dataset.id);
      if (spot) centerOn(spot.x, spot.y);
    }
    renderDetail();
    renderRecordList();
    draw();
  };
  const canvas = $("map");
  canvas.addEventListener("pointerdown", onPointerDown);
  canvas.addEventListener("pointermove", onPointerMove);
  canvas.addEventListener("pointerup", onPointerUp);
  canvas.addEventListener("pointercancel", onPointerUp);
  canvas.addEventListener("dblclick", onDoubleClick);
  canvas.addEventListener("wheel", onWheel, { passive: false });
  canvas.addEventListener("contextmenu", (event) => event.preventDefault());
  window.addEventListener("resize", () => {
    if (state.image) draw();
  });
  window.addEventListener("keydown", (event) => {
    const typing = ["INPUT", "TEXTAREA", "SELECT"].includes(event.target.tagName);
    if (event.key === "Escape" && state.modal) return closeModal();
    if (typing) return;
    if (event.key === "Escape") {
      if (state.draft) {
        state.draft = null;
        renderDetail();
        draw();
      } else if (state.drawing?.points.length) {
        state.drawing.points.pop();
        renderDetail();
        draw();
      } else if (state.drawing) {
        state.drawing = null;
        state.tool = "pan";
        setTool("pan");
        toast("路線仍保留，稍後可再按「畫路線」。");
      }
    }
    if (event.key === "Enter" && state.drawing) finishDrawing();
    if ((event.key === "Delete" || event.key === "Backspace") && state.selected && !state.modal) {
      if (state.selected.type === "spot") removeSpot(state.selected.id);
      if (state.selected.type === "route") removeRoute(state.selected.id);
    }
  });
  window.addEventListener("beforeunload", (event) => {
    if (!state.project || (!state.dirty && !state.recording)) return;
    fetch(`/api/projects/${state.project.id}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(state.project),
      keepalive: true,
    });
    event.preventDefault();
    event.returnValue = "";
  });
  setInterval(() => {
    if (!state.recording) return;
    const text = formatDuration(Date.now() - state.recording.started);
    if ($("liveTime")) $("liveTime").textContent = text;
    if ($("bannerTime")) $("bannerTime").textContent = text;
  }, 500);
}

function centerOn(nx, ny) {
  if (!imageSize()) return;
  const rect = $("map").getBoundingClientRect();
  const [sx, sy] = toScreen(nx, ny);
  state.camera.x += rect.width / 2 - sx;
  state.camera.y += rect.height / 2 - sy;
  draw();
}

async function boot() {
  bind();
  try {
    state.wifi = await api("/api/wifi/status");
  } catch (error) {
    state.wifi = { ok: false, error: error.message };
  }
  $("boot").classList.add("hidden");
  $("app").classList.remove("hidden");
  try {
    const projects = await api("/api/projects");
    if (projects.length) await openProject(projects[0].id);
    else showEmpty();
  } catch (error) {
    showEmpty();
    toast(error.message);
  }
  updateStatus();
  draw();
}

boot();
