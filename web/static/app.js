/* ============================================================
   CHILLQUARIUM 存档修改器 · 前端逻辑
   与 web/server.py 的 /api/state、/api/apply、/api/action 对接
   ============================================================ */
(function () {
  "use strict";

  const RARITY = ["普通", "稀有", "史诗", "传说", "神话"];
  // 底砂（Pebble）与灯光（Light）：名称来自游戏 MiscSaveData，颜色取自 Shop.scn 里 Color 常量的 RGBA
  const PEBBLES = [
    ["Ocean Floor", "海底"], ["Winter", "冬季"], ["Lavender", "薰衣草"],
    ["Mossy Meadow", "苔藓牧场"], ["Strawberry Fields", "草莓田"], ["Seafoam", "海水泡沫"],
    ["Ice Cream Sundae", "冰淇淋圣代"], ["Haunted Graveyard", "闹鬼墓地"],
    ["Radioactive", "核辐射"], ["Magma", "岩浆"], ["Gold", "黄金"], ["Rainbow", "彩虹"],
  ];
  const LIGHTS = [
    ["ffffffff", "高亮白"], ["003fffff", "绚丽蓝"], ["ffbf00ff", "柔和黄"],
    ["ff0000ff", "火热红"], ["00bdffff", "冰川蓝"], ["50ff00ff", "海洋绿"],
    ["9700ffff", "紫罗兰"],
  ];
  // 存档里 lamp_rainbow 为 true 时灯光循环变色，这里用一个哨兵值放在同一个下拉里
  const LAMP_RAINBOW = "__rainbow__";

  const COLOR = ["普通", "彩色", "金色", "彩虹"];
  const COLOR_KEYS = ["NORMAL", "PAINTED", "GOLDEN", "RAINBOW"];
  const COLOR_IMG_KEYS = COLOR_KEYS.map((key) => key.toLowerCase());
  const MAX_MERCY = "20000";

  const $ = (id) => document.getElementById(id);
  const $$ = (sel, root) => Array.from((root || document).querySelectorAll(sel));
  const zhCollator = new Intl.Collator("zh-Hans-CN", { sensitivity: "base" });

  const state = {
    data: null,
    busy: false,
    manifest: null,
    fishSel: new Set(),
    fishRows: [],
    fishLast: -1,
    fishSortKey: null,
    fishSortDesc: false,
    codexSel: new Set(),
    codexSortKey: "",
    codexSortDesc: true,
    codexColors: new Set(),
    codexRows: [],
    codexLast: -1,
    tank: null,
    backup: null
  };

  /* ---------------------------------------------------------- 基础工具 */
  function esc(value) {
    return String(value == null ? "" : value).replace(/[&<>"']/g, (ch) => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
    }[ch]));
  }

  function groupDigits(value) {
    let s = String(value == null ? "" : value).trim();
    if (!s) return "";
    let sign = "";
    if (s.charAt(0) === "-" || s.charAt(0) === "+") {
      sign = s.charAt(0);
      s = s.slice(1);
    }
    const dot = s.indexOf(".");
    let intPart = dot >= 0 ? s.slice(0, dot) : s;
    const fracPart = dot >= 0 ? s.slice(dot) : "";
    intPart = intPart.replace(/\B(?=(\d{3})+(?!\d))/g, ",");
    return sign + intPart + fracPart;
  }

  function trimFloat(value) {
    let s = String(value == null ? "" : value);
    if (s.indexOf(".") < 0) return s;
    s = s.replace(/0+$/, "");
    if (s.charAt(s.length - 1) === ".") s = s.slice(0, -1);
    return s;
  }

  /* 游戏内金钱缩写：B = 十亿、T = 万亿、Q = 千万亿，顺序 Q > T > B。 */
  // 游戏金钱只到 Q 档（1e15），而且存档里存的是「分」：显示值 = 存档 / 100
  const MONEY_LADDER = [[1e15, "Q"], [1e12, "T"], [1e9, "B"], [1e6, "M"], [1e3, "K"]];

  function rawToDollars(raw) {
    const text = String(raw ?? "0");
    if (!/^\d+$/.test(text)) return String(Number(text) / 100);
    const cents = BigInt(text);
    return String(cents / 100n) + "." + String(cents % 100n).padStart(2, "0");
  }

  function gameMoney(value, isCents) {
    const n = Number(String(value == null ? 0 : value).replace(/,/g, ""));
    if (!isFinite(n)) return "—";
    const neg = n < 0;
    // 金钱、历史最高金钱在存档里是「分」；被动收入是元/秒，不用除
    const abs = Math.abs(n) / (isCents === false ? 1 : 100);
    if (abs < 1e3) return (neg ? "-" : "") + trimFloat(abs.toFixed(2));
    if (abs >= 1e20) {                      // 超过 Q 档以后游戏用科学计数
      const exp = Math.floor(Math.log10(abs));
      const mant = abs / Math.pow(10, exp);
      return (neg ? "-" : "") + mant.toFixed(2) + "e" + exp;
    }
    for (let k = 0; k < MONEY_LADDER.length; k += 1) {
      const unit = MONEY_LADDER[k];
      if (abs >= unit[0]) return (neg ? "-" : "") + (abs / unit[0]).toFixed(3) + unit[1];
    }
    return (neg ? "-" : "") + trimFloat(abs.toFixed(2));
  }

  function fmtInt(value) {
    const n = Number(value);
    if (!isFinite(n)) return String(value == null ? "—" : value);
    return groupDigits(String(Math.trunc(n)));
  }

  function debounce(fn, wait) {
    let timer = null;
    return function () {
      clearTimeout(timer);
      timer = setTimeout(fn, wait);
    };
  }

  function toast(message, kind) {
    const el = $("toast");
    if (!el) return;
    el.textContent = message || "";
    el.className = "toast show" + (kind ? " " + kind : "");
    clearTimeout(toast._timer);
    toast._timer = setTimeout(() => {
      el.className = "toast" + (kind ? " " + kind : "");
    }, 3600);
  }

  function setStatus(text) {
    // 底栏固定显示「使用提醒」，动态状态交给右上角状态点和 toast
    const el = $("statusText");
    if (el) el.title = text || "";
  }

  function setBusy(on) {
    state.busy = !!on;
    document.querySelector(".shell").inert = state.busy;
    syncApplyDisabled();
  }

  function syncApplyDisabled() {
    const btn = $("applyBtn");
    if (!btn) return;
    const d = state.data;
    btn.disabled = state.busy || !d || !d.ok || d.game_running !== false;
  }

  async function api(path, payload) {
    const init = {
      method: payload === undefined ? "GET" : "POST",
      cache: "no-store",
      headers: {}
    };
    if (payload !== undefined) {
      init.headers["Content-Type"] = "application/json";
      init.headers["X-Editor-Token"] = document.querySelector('meta[name="editor-token"]').content;
      init.body = JSON.stringify({ ...payload, revision: state.data?.revision });
    }
    const res = await fetch(path, init);
    let data = null;
    try {
      data = await res.json();
    } catch (e) {
      data = { ok: false, error: "服务返回了无法解析的内容（HTTP " + res.status + "）" };
    }
    if (!res.ok && data && data.ok !== false) {
      data = { ok: false, error: data.error || ("HTTP " + res.status) };
    }
    return data;
  }

  /* ---------------------------------------------------------- 图片 */
  let artTimer;
  async function loadManifest() {
    clearTimeout(artTimer);
    try {
      const res = await api("/img/variants.json");
      state.manifest = res;
      $("artInfo").textContent = res.status || "暂无鱼图";
      if (res.loading) artTimer = setTimeout(loadManifest, 650);
      $$("img[data-base]").forEach((img) => {
        img.src = variantUrl(img.dataset.base, Number(img.dataset.color));
      });
    } catch {
      $("artInfo").textContent = "暂无鱼图";
    }
  }

  function variantUrl(base, color) {
    const files = state.manifest?.images?.[base]?.files;
    const name = files?.[COLOR_IMG_KEYS[color]] || files?.normal;
    return name ? "img/thumbs/" + encodeURIComponent(name) : "img/clownfish.png";
  }

  function imageTag(base, color, alt, cls) {
    return '<img class="' + esc(cls || "") + '" data-base="' + esc(base) +
      '" data-color="' + esc(color) + '" src="' + esc(variantUrl(base, color)) +
      '" alt="' + esc(alt || "") + '" loading="lazy">';
  }

  function fillSelect(sel, pairs) {
    if (!sel) return;
    const prev = sel.value;
    const rows = ['<option value=""></option>'];
    (pairs || []).forEach((pair) => {
      rows.push('<option value="' + esc(pair[0]) + '">' + esc(pair[1]) + "</option>");
    });
    sel.innerHTML = rows.join("");
    if (Array.prototype.some.call(sel.options, (o) => o.value === prev)) {
      sel.value = prev;
    } else {
      sel.value = "";
    }
  }

  function packPairs() {
    const list = [];
    const seen = new Set();
    ((state.data && state.data.species) || []).forEach((sp) => {
      if (!seen.has(sp.pack)) { seen.add(sp.pack); list.push([sp.pack, sp.pack]); }
    });
    return list;
  }

  function initBaseFilters() {
    fillSelect($("fRarity"), RARITY.map((label, i) => [String(i), label]));
    fillSelect($("fColor"), COLOR.map((label, i) => [String(i), label]));
    fillSelect($("cRarity"), RARITY.map((label, i) => [String(i), label]));
  }

  /* ---------------------------------------------------------- 页面切换 */
  function bindTabs() {
    $$(".tab").forEach((btn) => {
      btn.addEventListener("click", () => switchTab(btn.dataset.tab));
    });
  }

  function switchTab(name) {
    $$(".tab").forEach((btn) => btn.classList.toggle("active", btn.dataset.tab === name));
    $$(".page").forEach((page) => page.classList.toggle("active", page.id === "page-" + name));
    if (name === "fish") renderFish();
    if (name === "tank") renderTankPicker();
    if (name === "collection") renderCodex();
    if (name === "archive") renderArchive();
  }

  /* ---------------------------------------------------------- 启动 */
  async function boot() {
    document.addEventListener("error", (e) => {
      const img = e.target;
      if (img instanceof HTMLImageElement && img.src.includes("/img/thumbs/")) {
        img.src = "img/clownfish.png";
      }
    }, true);
    bindTabs();
    bindOverview();
    bindFish();
    bindTank();
    bindCollection();
    bindArchive();
    bindGlobals();
    initBaseFilters();
    await loadState(false);
    loadManifest();
  }

  async function loadState(showError) {
    if (state.busy) return;
    setBusy(true);
    setStatus("正在读取存档…");
    try {
      const data = await api("/api/state");
      state.data = data;
      resetSelections();
      pruneSelections();
      if (!data.ok) {
        renderAll({ fillOverview: true });
        const msg = data.error || "读取存档失败";
        setStatus(msg);
        if (showError) toast(msg, "err");
        return;
      }
      renderAll({ fillOverview: true });
      const meta = data.meta || {};
      setStatus("已读取存档 · " + meta.fish + " 条鱼 · " + meta.tanks +
        " 个鱼缸 · 图鉴 " + meta.species_unlocked + "/" + meta.species_total);
    } catch (e) {
      setStatus("无法连接本地服务：" + e.message);
      toast("无法连接本地服务：" + e.message, "err");
    } finally {
      setBusy(false);
    }
  }

  /* ---------------------------------------------------------- 渲染总入口 */
  function renderAll(opts) {
    if (!state.data) return;
    renderGamePill();
    renderOverviewMetrics();
    if (opts && opts.fillOverview) fillOverviewFields();
    renderSide();
    renderFishFilterOptions();
    renderFish();
    renderTankPicker();
    renderTankForm();
    renderCodexFilterOptions();
    renderCodex();
    renderArchive();
    syncApplyDisabled();
  }

  function resetSelections() {
    state.fishSel.clear();
    state.fishLast = -1;
    state.codexSel.clear();
    state.codexLast = -1;
    state.backup = null;
  }

  function pruneSelections() {
    const d = state.data;
    if (!d) return;
    const ids = new Set((d.fish || []).map((f) => f.id));
    state.fishSel = new Set(Array.from(state.fishSel).filter((id) => ids.has(id)));
    const names = new Set((d.species || []).map((s) => s.en));
    state.codexSel = new Set(Array.from(state.codexSel).filter((n) => names.has(n)));
    const tanks = (d.tanks || []).map((t) => t.n);
    if (state.tank != null && tanks.indexOf(state.tank) < 0) state.tank = null;
    if (state.tank == null && tanks.length) state.tank = tanks[0];
  }

  function renderGamePill() {
    const pill = $("gamePill");
    if (!pill) return;
    const d = state.data;
    if (!d) { pill.className = "pill pill-idle"; pill.textContent = "读取中…"; return; }
    if (!d.has_save) {
      pill.className = "pill pill-err";
      pill.textContent = d.save_dir ? "读取失败 · 可尝试还原" : "未找到存档目录";
      return;
    }
    if (d.game_running == null) { pill.className = "pill pill-err"; pill.textContent = "游戏状态未知 · 禁止写入"; return; }
    if (d.game_running) {
      pill.className = "pill pill-busy";
      pill.textContent = "游戏运行中 · 请先退出";
      return;
    }
    pill.className = "pill pill-ok";
    pill.textContent = "游戏未运行 · 可保存";
  }

  /* ---------------------------------------------------------- 总览 */
  const overviewFields = {
    money: "fMoney", passive_income: "fPassive", num_packs_opened: "fPacks",
    mercy_timer: "fMercy", mythic_mercy_timer: "fMythic",
    painted_mythic_mercy_timer: "fPainted", rainbow_mercy_timer: "fRainbow"
  };
  function fillOverviewFields() {
    const d = state.data;
    if (!d || !d.ok) { for (const id of Object.values(overviewFields)) $(id).value = ""; return; }
    const o = d.overview || {};
    $("fMoney").value = groupDigits(rawToDollars(o.money) || "0");
    $("fPassive").value = o.passive_income || "";
    $("fPacks").value = o.num_packs_opened || "";
    $("fMercy").value = o.mercy_timer || "";
    $("fMythic").value = o.mythic_mercy_timer || "";
    $("fPainted").value = o.painted_mythic_mercy_timer || "";
    $("fRainbow").value = o.rainbow_mercy_timer || "";
    for (const id of Object.values(overviewFields)) $(id).defaultValue = $(id).value;
  }

  function renderOverviewMetrics() {
    const d = state.data;
    if (!d) return;
    const o = d.overview || {};
    const m = d.meta || {};
    if (!d.ok) {
      $("mMoney").textContent = "—";
      $("mMoneyFull").textContent = "—";
      $("mPassive").textContent = "—";
      $("mFish").textContent = "—";
      $("mCodex").textContent = "—";
      return;
    }
    $("mMoney").textContent = gameMoney(o.money);
    $("mMoneyFull").textContent = "完整数值 · " + groupDigits(rawToDollars(o.money) || "0");
    $("mPassive").textContent = gameMoney(o.passive_income, false);
    $("mFish").textContent = fmtInt(m.fish || 0);
    $("mCodex").textContent = (m.species_unlocked || 0) + " / " + (m.species_total || 182);
  }

  function renderSide() {
    const d = state.data;
    if (!d) return;
    const m = d.meta || {};
    $("sTanks").textContent = m.tanks || 0;
    $("sFish").textContent = fmtInt(m.fish || 0);
    $("sSpecies").textContent = (m.species_unlocked || 0) + " / " + (m.species_total || 182);
    $("sBackups").textContent = d.backups || 0;

    const host = $("tanks");
    const tanks = d.tanks || [];
    if (!tanks.length) {
      host.innerHTML = '<li><span style="grid-column:1/-1;color:var(--ink-faint)">暂无鱼缸数据</span></li>';
      return;
    }
    host.innerHTML = tanks.map((t) =>
      "<li><b>T" + esc(t.n) + "</b><span>" + esc(t.nickname || "未命名") +
      "</span><em>" + esc(t.fish) + " / " + esc(t.cap) + "</em></li>"
    ).join("");
  }

  function bindOverview() {
    $$("[data-mercy]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const input = $(btn.dataset.mercy);
        if (input) { input.value = MAX_MERCY; input.focus(); }
      });
    });
    $("allMercy").addEventListener("click", () => {
      $$("[data-mercy]").forEach((btn) => {
        const input = $(btn.dataset.mercy);
        if (input) input.value = MAX_MERCY;
      });
      toast("四项保底已填为 20000，记得应用保存。", "ok");
    });
    $$("[data-max]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const max = (state.data && state.data.meta && state.data.meta.max_money) || "";
        $("fMoney").value = groupDigits(max);   // MAX_MONEY 本身就是游戏显示值（元）
      });
    });
    $("applyBtn").addEventListener("click", saveOverview);
  }

  async function saveOverview() {
    if (state.busy) return;
    const d = state.data;
    if (!d || !d.ok) { toast("没有可保存的存档。", "err"); return; }
    if (d.game_running == null) { toast("请先确认游戏运行状态。", "err"); return; }
    if (d.game_running !== false) { toast("检测到 Chillquarium.exe 正在运行，请先完全退出游戏。", "err"); return; }
    const payload = {};
    for (const [key, id] of Object.entries(overviewFields)) {
      if ($(id).value !== $(id).defaultValue) payload[key] = $(id).value;
    }
    if (!Object.keys(payload).length) { toast("总览没有需要保存的变更。", "ok"); return; }
    setBusy(true);
    setStatus("正在校验并写入存档…");
    try {
      const res = await api("/api/apply", payload);
      if (!res || res.ok !== true) {
        const msg = (res && res.error) || "保存失败";
        setStatus(msg);
        toast(msg, "err");
        return;
      }
      state.data = res;
      pruneSelections();
      renderAll({ fillOverview: true });
      const msg = res.message || "已保存";
      setStatus(msg + (res.backup_name ? " · 备份 " + res.backup_name : ""));
      toast(msg, "ok");
    } catch (e) {
      setStatus("保存失败：" + e.message);
      toast("保存失败：" + e.message, "err");
    } finally {
      setBusy(false);
    }
  }

  /* ---------------------------------------------------------- 统一动作 */
  async function act(action, extra) {
    if (state.busy) return null;
    setBusy(true);
    setStatus("正在保存…");
    try {
      const payload = Object.assign({ action: action }, extra || {});
      const res = await api("/api/action", payload);
      if (!res || res.ok !== true) {
        if (action === "config.save" && res?.revision && Array.isArray(res.backup_list)) {
          state.data = res;
          resetSelections();
          renderAll({ fillOverview: true });
        }
        const msg = (res && res.error) || "操作失败";
        setStatus(msg);
        toast(msg, "err");
        return null;
      }
      if (!Array.isArray(res.fish)) {
        // open_dir 这类不返回整页状态的动作
        toast(res.message || "已完成", "ok");
        setStatus(res.message || "已完成");
        return res;
      }
      state.data = res;
      pruneSelections();
      const reload = action === "backup.restore" || action === "config.save";
      if (reload || action === "fish.delete" || action === "fish.move") resetSelections();
      renderAll({ fillOverview: reload });
      const msg = res.message || "已保存";
      setStatus(msg + (res.backup_name ? " · 备份 " + res.backup_name : ""));
      toast(msg, "ok");
      return res;
    } catch (e) {
      setStatus("操作失败：" + e.message);
      toast("操作失败：" + e.message, "err");
      return null;
    } finally {
      setBusy(false);
    }
  }

  /* ---------------------------------------------------------- 鱼类 */
  function renderFishFilterOptions() {
    const d = state.data;
    if (!d) return;
    fillSelect($("fTank"), ((d.tanks || [])).map((t) => [String(t.n), "T" + t.n + " · " + (t.nickname || "未命名")]));
    fillSelect($("fPack"), packPairs());
  }

  function fishFiltered() {
    const d = state.data;
    if (!d || !d.fish) return [];
    const tank = $("fTank").value;
    const pack = $("fPack").value;
    const rarity = $("fRarity").value;
    const color = $("fColor").value;
    const stage = $("fStage").value;
    const q = String($("fSearch").value || "").trim().toLowerCase();
    return d.fish.filter((f) => {
      if (tank !== "" && String(f.tank) !== tank) return false;
      if (pack !== "" && f.pack !== pack) return false;
      if (rarity !== "" && String(f.rarity) !== rarity) return false;
      if (color !== "" && String(f.color) !== color) return false;
      if (stage === "adult" && f.stage !== "成年") return false;
      if (stage === "baby" && f.stage !== "未成年") return false;
      if (q) {
        const hay = [f.zh, f.en, f.base, f.nickname, f.pack].join(" ").toLowerCase();
        if (hay.indexOf(q) < 0) return false;
      }
      return true;
    });
  }

  function sortFish(rows) {
    const key = state.fishSortKey;
    if (!key) return rows;
    const dir = state.fishSortDesc ? -1 : 1;
    const value = (f) => {
      switch (key) {
        case "tank": return f.tank;
        case "rarity": return f.rarity;
        case "color": return f.color;
        case "level": return f.level;
        case "xp": return f.xp;
        case "stage": return f.stage === "成年" ? 1 : 0;
        case "pack": return f.pack;
        case "zh": return f.zh;
        default: return f[key];
      }
    };
    return rows.slice().sort((a, b) => {
      const va = value(a);
      const vb = value(b);
      if (typeof va === "number" && typeof vb === "number") return (va - vb) * dir;
      return zhCollator.compare(String(va), String(vb)) * dir;
    });
  }

  function renderFish() {
    const d = state.data;
    if (!d) return;
    const body = $("fishBody");
    const rows = sortFish(fishFiltered());
    state.fishRows = rows;
    if (!rows.length) {
      body.innerHTML = '<tr class="empty-row"><td colspan="8">没有匹配的鱼。可以调整筛选，或先到「存档」确认读取的是正确的 V7 目录。</td></tr>';
    } else {
      body.innerHTML = rows.map((f, idx) => {
        const selected = state.fishSel.has(f.id);
        return '<tr data-id="' + esc(f.id) + '" data-idx="' + idx + '" class="' +
          (selected ? "selected" : "") + '">' +
          '<td class="cell-mono">' + esc(f.tank) + "</td>" +
          '<td><span class="cell-zh">' + esc(f.zh) + '</span><span class="cell-en">' + esc(f.en) + "</span></td>" +
          "<td>" + esc(f.pack) + "</td>" +
          '<td><span class="tag rarity-' + esc(f.rarity) + '">' + esc(RARITY[f.rarity] || f.rarity) + "</span></td>" +
          '<td class="color-' + esc(f.color) + '">' + esc(COLOR[f.color] || f.color) + "</td>" +
          '<td class="cell-mono">' + esc(f.level) + "</td>" +
          '<td class="cell-mono">' + esc(fmtInt(f.xp)) + "</td>" +
          '<td class="' + (f.stage === "成年" ? "stage-adult" : "stage-baby") + '">' + esc(f.stage) + "</td>" +
          "</tr>";
      }).join("");
    }
    $$("#fishTable th[data-sort]").forEach((th) => {
      th.classList.toggle("sorted-asc", state.fishSortKey === th.dataset.sort && !state.fishSortDesc);
      th.classList.toggle("sorted-desc", state.fishSortKey === th.dataset.sort && state.fishSortDesc);
    });
    updateFishSelectionUI();
    $("fishCount").textContent = "显示 " + rows.length + " / 共 " + ((d.fish || []).length) + " 条";
  }

  function updateFishSelectionUI() {
    const rows = state.fishRows;
    $$("#fishBody tr[data-id]").forEach((tr) => {
      tr.classList.toggle("selected", state.fishSel.has(tr.dataset.id));
    });
    const shown = rows.length;
    const sel = rows.reduce((n, f) => n + (state.fishSel.has(f.id) ? 1 : 0), 0);
    $("fishSelInfo").textContent = "共 " + shown + " 条 · 已选 " + sel + " 条";
    const box = $("fishSelectAll");
    box.checked = shown > 0 && sel === shown;
    box.indeterminate = sel > 0 && sel < shown;
  }

  function selectedFish() {
    if (!state.data || !state.data.fish) return [];
    return state.data.fish.filter((f) => state.fishSel.has(f.id));
  }

  function toggleFishRow(id, idx, event) {
    if (event && event.shiftKey && state.fishLast >= 0) {
      const a = Math.min(state.fishLast, idx);
      const b = Math.max(state.fishLast, idx);
      const additive = event.ctrlKey || event.metaKey;
      if (!additive) state.fishSel.clear();
      for (let i = a; i <= b && i < state.fishRows.length; i++) {
        state.fishSel.add(state.fishRows[i].id);
      }
    } else if (event && (event.ctrlKey || event.metaKey)) {
      if (state.fishSel.has(id)) state.fishSel.delete(id);
      else state.fishSel.add(id);
    } else {
      state.fishSel = new Set([id]);
    }
    state.fishLast = idx;
    updateFishSelectionUI();
  }

  function bindFish() {
    ["fTank", "fPack", "fRarity", "fColor", "fStage"].forEach((id) => {
      $(id).addEventListener("change", () => {
        state.fishSel.clear();
        state.fishLast = -1;
        renderFish();
      });
    });
    $("fSearch").addEventListener("input", debounce(() => {
      state.fishSel.clear();
      state.fishLast = -1;
      renderFish();
    }, 140));
    $("fishReset").addEventListener("click", () => {
      ["fTank", "fPack", "fRarity", "fColor", "fStage"].forEach((id) => { $(id).value = ""; });
      $("fSearch").value = "";
      state.fishSel.clear();
      state.fishLast = -1;
      renderFish();
    });
    $$("#fishTable th[data-sort]").forEach((th) => {
      th.addEventListener("click", () => {
        const key = th.dataset.sort;
        if (state.fishSortKey === key) state.fishSortDesc = !state.fishSortDesc;
        else { state.fishSortKey = key; state.fishSortDesc = false; }
        renderFish();
      });
    });
    $("fishBody").addEventListener("click", (e) => {
      const tr = e.target.closest("tr[data-id]");
      if (!tr) return;
      toggleFishRow(tr.dataset.id, Number(tr.dataset.idx), e);
    });
    $("fishBody").addEventListener("dblclick", (e) => {
      const tr = e.target.closest("tr[data-id]");
      if (!tr) return;
      openFishDetail(tr.dataset.id);
    });
    $("fishSelectAll").addEventListener("change", () => {
      const on = $("fishSelectAll").checked;
      if (on) state.fishRows.forEach((f) => state.fishSel.add(f.id));
      else state.fishRows.forEach((f) => state.fishSel.delete(f.id));
      updateFishSelectionUI();
    });
    $("addFishBtn").addEventListener("click", openAddFish);
    $$("[data-fish-act]").forEach((btn) => {
      btn.addEventListener("click", () => fishAction(btn.dataset.fishAct));
    });
  }

  async function fishAction(action) {
    const rows = selectedFish();
    if (!rows.length) { toast("请先选择鱼。", "err"); return; }
    const ids = rows.map((f) => f.id);
    if (action === "adult") {
      await act("fish.adult", { ids: ids });
      return;
    }
    if (action === "lock") {
      const allLocked = rows.every((f) => f.locked);
      await act("fish.batch", { ids: ids, fields: { locked: !allLocked } });
      return;
    }
    if (action === "color") { openColorDialog(ids); return; }
    if (action === "batch") { openBatchEdit(ids); return; }
    if (action === "move") { openMoveDialog(ids); return; }
    if (action === "delete") {
      const ok = await confirmDialog("删除鱼", "确定从存档中删除选中的 " + ids.length +
        " 条鱼吗？此操作会立即写入存档，但保存前会自动备份。", "删除", true);
      if (ok) await act("fish.delete", { ids: ids });
    }
  }

  function openFishDetail(id) {
    const f = (state.data.fish || []).find((x) => x.id === id);
    if (!f) return;
    const sp = (state.data.species || []).find((x) => x.base === f.base);
    const pack = sp ? sp.pack : f.pack;
    const colorOptions = COLOR.map((label, i) =>
      '<option value="' + i + '"' + (i === f.color ? " selected" : "") + ">" + label + "</option>").join("");
    const rarityOptions = RARITY.map((label, i) =>
      '<option value="' + i + '"' + (i === f.rarity ? " selected" : "") + ">" + label + "</option>").join("");
    const html =
      '<div class="fish-hero">' +
        '<div class="fish-hero-info">' +
          '<span class="fish-hero-tag">' + esc(pack) + " · " + esc(RARITY[f.rarity] || "") + " · 鱼缸 T" + esc(f.tank) + "</span>" +
          '<h3 class="fish-hero-name">' + esc(f.zh) + "</h3>" +
          '<p class="fish-hero-en">' + esc(f.en) + "</p>" +
        "</div>" +
        '<div class="portrait" id="mdPortrait">' + imageTag(f.base, f.color, f.zh) + "</div>" +
      "</div>" +
      '<div class="form-grid fish-form">' +
          "<label>等级</label><div class=\"field-control\"><input id=\"mdLevel\" type=\"text\" value=\"" + esc(f.level) + "\"><button class=\"mini\" id=\"mdAdult\">一键成年</button></div>" +
          "<label>经验 XP</label><input id=\"mdXp\" type=\"text\" value=\"" + esc(f.xp) + "\">" +
          "<label>稀有度</label><select id=\"mdRarity\">" + rarityOptions + "</select>" +
          "<label>颜色</label><select id=\"mdColor\">" + colorOptions + "</select>" +
          "<label>昵称</label><input id=\"mdNick\" type=\"text\" value=\"" + esc(f.nickname) + "\">" +
          "<label>锁定</label><label class=\"check\"><input type=\"checkbox\" id=\"mdLocked\"" + (f.locked ? " checked" : "") + "> 锁定这条鱼</label>" +
          '<p class="hint-line">等级 2 即成年；一键成年会同时把经验补到 100 万。稀有度上限为神话（4）。</p>' +
      "</div>";

    openModal({
      eyebrow: "FISH / " + f.base.toUpperCase(),
      title: "编辑鱼",
      sub: "",
      html: html,
      width: "fit-content",
      buttons: [
        { text: "取消", cls: "ghost" },
        {
          text: "应用修改", cls: "primary",
          onClick: async () => {
            const fields = {
              level: $("mdLevel").value,
              xp: $("mdXp").value,
              rarity: $("mdRarity").value,
              color: $("mdColor").value,
              nickname: $("mdNick").value,
              locked: $("mdLocked").checked ? "1" : "0"
            };
            const res = await act("fish.update", { id: f.id, fields: fields });
            if (res) closeModal();
          }
        }
      ]
    });
    $("mdAdult").addEventListener("click", () => {
      $("mdLevel").value = "2";
      const xp = parseInt(String($("mdXp").value).replace(/,/g, ""), 10) || 0;
      $("mdXp").value = String(Math.min(Math.max(xp, 1000000), 1000000000));
    });
    $("mdColor").addEventListener("change", () => {
      const c = Number($("mdColor").value);
      $("mdPortrait").innerHTML = imageTag(f.base, c, f.zh);
    });
    // 避免 unused 警告（不影响运行）
  }

  function openColorDialog(ids) {
    const first = (state.data.fish || []).find((f) => f.id === ids[0]);
    if (!first) return;
    let chosen = first.color;
    const cards = COLOR.map((label, i) =>
      '<label class="variant-card" data-color="' + i + '">' +
        imageTag(first.base, i, label) +
        "<b>" + esc(label) + "</b><small>" + esc(COLOR_KEYS[i]) + "</small>" +
        '<div class="check">' + (i === chosen ? "已选择" : "点击选择") + "</div>" +
      "</label>").join("");
    openModal({
      eyebrow: "BATCH COLOR",
      title: "一键调整颜色",
      sub: "将统一设置选中的 " + ids.length + " 条鱼",
      html: '<p class="hint" style="margin-left:0;margin-right:0">彩色只对拥有彩色变体的鱼种有效；若其中有不支持彩色的鱼，整批会失败并给出提示。</p>' +
            '<div class="variant-cards" id="colorCards">' + cards + "</div>",
      width: "min(760px, 100%)",
      buttons: [
        { text: "取消", cls: "ghost" },
        {
          text: "应用颜色", cls: "primary",
          onClick: async () => {
            const res = await act("fish.batch", { ids: ids, fields: { color: chosen } });
            if (res) closeModal();
          }
        }
      ]
    });
    $$("#colorCards .variant-card").forEach((card) => {
      card.addEventListener("click", () => {
        chosen = Number(card.dataset.color);
        $$("#colorCards .variant-card").forEach((c) => {
          c.classList.toggle("selected", Number(c.dataset.color) === chosen);
          const hint = c.querySelector(".check");
          if (hint) hint.textContent = Number(c.dataset.color) === chosen ? "已选择" : "点击选择";
        });
      });
    });
    $$("#colorCards .variant-card").forEach((c) => {
      c.classList.toggle("selected", Number(c.dataset.color) === chosen);
    });
  }

  function openBatchEdit(ids) {
    const html =
      '<div class="form-grid">' +
        "<label>等级</label><input id=\"mbLevel\" type=\"text\" placeholder=\"留空 = 不修改\">" +
        "<label>经验 XP</label><input id=\"mbXp\" type=\"text\" placeholder=\"留空 = 不修改\">" +
        "<label>稀有度</label><select id=\"mbRarity\"><option value=\"\">不修改</option>" +
          RARITY.map((x, i) => '<option value="' + i + '">' + x + "</option>").join("") + "</select>" +
        "<label>颜色</label><select id=\"mbColor\"><option value=\"\">不修改</option>" +
          COLOR.map((x, i) => '<option value="' + i + '">' + x + "</option>").join("") + "</select>" +
        "<label>昵称</label><input id=\"mbNick\" type=\"text\" placeholder=\"留空 = 不修改\">" +
        "<label></label><label class=\"check\"><input type=\"checkbox\" id=\"mbNickClear\"> 清空所选鱼的昵称</label>" +
        "<label>锁定</label><select id=\"mbLock\"><option value=\"\">不修改</option><option value=\"1\">上锁</option><option value=\"0\">解锁</option></select>" +
      "</div>";
    openModal({
      eyebrow: "BATCH EDIT",
      title: "批量修改",
      sub: "共 " + ids.length + " 条鱼；留空的字段不会写入。",
      html: html,
      width: "min(560px, 100%)",
      buttons: [
        { text: "取消", cls: "ghost" },
        {
          text: "应用修改", cls: "primary",
          onClick: async () => {
            const fields = {};
            if (String($("mbLevel").value).trim() !== "") fields.level = $("mbLevel").value;
            if (String($("mbXp").value).trim() !== "") fields.xp = $("mbXp").value;
            if ($("mbRarity").value !== "") fields.rarity = $("mbRarity").value;
            if ($("mbColor").value !== "") fields.color = $("mbColor").value;
            if ($("mbNickClear").checked) fields.nickname = "";
            else if (String($("mbNick").value).trim() !== "") fields.nickname = $("mbNick").value;
            if ($("mbLock").value !== "") fields.locked = $("mbLock").value;
            if (!Object.keys(fields).length) { toast("没有填写任何要修改的字段。", "err"); return; }
            const res = await act("fish.batch", { ids: ids, fields: fields });
            if (res) closeModal();
          }
        }
      ]
    });
  }

  function openMoveDialog(ids) {
    const species = (state.data && state.data.species) || [];
    const tanks = (state.data && state.data.tanks) || [];
    const picked = ((state.data && state.data.fish) || []).filter((f) => ids.indexOf(f.id) >= 0);
    const waterOf = (f) => {
      const sp = species.find((x) => x.base === f.base);
      return sp ? Number(sp.water) : -1;
    };
    const waters = new Set(picked.map(waterOf));
    if (waters.size > 1) {
      toast("选中的鱼分属淡水/海水，请分开移动。", "err");
      return;
    }
    const water = waters.size ? Array.from(waters)[0] : -1;
    const WATER_NAME = ["淡水", "海水"];
    const okTanks = tanks.filter((t) => water < 0 || Number(t.water_type) === water);
    if (!okTanks.length) { toast("没有相同水域的空位鱼缸。", "err"); return; }
    const options = okTanks.map((t) =>
      '<option value="' + t.n + '">T' + t.n + " · " + esc(t.nickname || "未命名") +
      "（" + t.fish + " / " + esc(t.cap) + " · " + WATER_NAME[Number(t.water_type)] + "）</option>").join("");
    const html = '<div class="form-grid"><label>目标鱼缸</label><select id="mvTank">' +
      options + "</select></div>" +
      '<p class="hint" style="margin-left:0;margin-right:0">目标鱼缸容量不足时，操作会被拒绝；可以先去鱼缸页扩容。</p>';
    openModal({
      eyebrow: "MOVE FISH",
      title: "移动鱼",
      sub: "共 " + ids.length + " 条鱼",
      html: html,
      width: "min(480px, 100%)",
      buttons: [
        { text: "取消", cls: "ghost" },
        {
          text: "移动", cls: "primary",
          onClick: async () => {
            const tank = $("mvTank").value;
            if (tank === "") { toast("请选择目标鱼缸。", "err"); return; }
            const res = await act("fish.move", { ids: ids, tank: tank });
            if (res) closeModal();
          }
        }
      ]
    });
  }

  function openAddFish() {
    const d = state.data;
    const species = d.species || [];
    if (!species.length) { toast("当前存档没有可用的鱼种数据。", "err"); return; }
    const WATER_NAME = ["淡水", "海水"];
    let base = "";

    const list = species.map((sp) =>
      '<div class="pick-item" data-base="' + esc(sp.base) + '">' +
        '<span class="n">' + esc(RARITY[sp.rarity] || "") + "</span>" +
        '<span class="t">' + esc(sp.zh) + ' <small style="color:var(--ink-faint)">' + esc(sp.en) + "</small></span>" +
        '<span class="c">' + esc(sp.pack) + "</span>" +
      "</div>").join("");
    const packNames = Array.from(new Set(species.map((sp) => sp.pack)));

    const html =
      '<div class="add-layout">' +
        '<div class="add-left">' +
          '<div class="add-filters">' +
            '<select id="addPack"><option value="">全部鱼苗包</option>' +
              packNames.map((n) => '<option value="' + esc(n) + '">' + esc(n) + "</option>").join("") +
            "</select>" +
            '<input id="addSearch" type="search" placeholder="搜索中文名 / 英文名" autocomplete="off">' +
          "</div>" +
          '<div class="pick-list" id="addList">' + list + "</div>" +
        "</div>" +
        '<div class="add-form">' +
          '<label>鱼种</label>' +
          '<div class="add-picked">' +
            '<div class="add-picked-txt" id="addSelected">—</div>' +
            '<div class="add-picked-img" id="addPickImg"></div>' +
          "</div>" +
          '<label>鱼缸</label><select id="addTank"></select>' +
          '<label>颜色</label><select id="addColor">' +
            COLOR.map((x, i) => '<option value="' + i + '">' + x + "</option>").join("") +
          "</select>" +
          '<label>数量</label><input id="addCount" type="text" value="1">' +
          '<label>状态</label><select id="addStage">' +
            '<option value="1">未成年</option><option value="2">成年</option>' +
          "</select>" +
          '<label>经验</label><input id="addXp" type="text" value="0">' +
          '<label>昵称</label><input id="addNick" type="text" value="">' +
        "</div>" +
      "</div>";

    openModal({
      eyebrow: "ADD FISH",
      title: "添加鱼",
      sub: "从 182 个官方鱼种中选择；容量不足会自动拒绝。",
      html: html,
      width: "min(900px, 100%)",
      buttons: [
        { text: "关闭", cls: "ghost" },
        {
          text: "添加", cls: "primary",
          onClick: async () => {
            if (!base) { toast("请选择鱼种。", "err"); return; }
            const tank = $("addTank").value;
            if (tank === "") { toast("请选择鱼缸。", "err"); return; }
            const stage = Number($("addStage").value) || 1;
            const payload = {
              tank: tank,
              base: base,
              color: $("addColor").value,
              count: $("addCount").value,
              level: stage,
              xp: $("addXp").value,
              nickname: $("addNick").value
            };
            const res = await act("fish.add", payload);
            if (!res) return;                       // 失败保持窗口，方便改参数
            refreshTanks();                          // 鱼数/容量已变，刷新下拉
            $("addCount").value = "1";
            $("addNick").value = "";
            // 故意不关窗口：可以连续添加
          }
        }
      ]
    });

    const listEl = $("addList");
    const searchEl = $("addSearch");
    const packEl = $("addPack");
    const selectedEl = $("addSelected");
    const pickImgEl = $("addPickImg");

    const tankLabel = (t) =>
      "T" + t.n + " · " + (t.nickname || "未命名") + "　" + t.fish + "/" + t.cap;

    // 目标鱼缸只保留与鱼种水域一致的，并把鱼数/容量写进选项
    const refreshTanks = () => {
      const sel = $("addTank");
      if (!sel) return;
      const prev = sel.value;
      const sp = species.find((x) => x.base === base);
      const water = sp ? Number(sp.water) : null;
      const tanks = (state.data && state.data.tanks) || [];
      const ok = tanks.filter((t) => water === null || Number(t.water_type) === water);
      sel.innerHTML = ok.length
        ? ok.map((t) => '<option value="' + t.n + '">' + esc(tankLabel(t)) + "</option>").join("")
        : '<option value="">（没有匹配水域的鱼缸）</option>';
      if (Array.from(sel.options).some((o) => o.value === prev)) sel.value = prev;
    };

    const refreshPickImg = () => {
      if (!base) { pickImgEl.innerHTML = ""; return; }
      const color = Number($("addColor").value) || 0;
      pickImgEl.innerHTML = imageTag(base, color, "鱼图");
    };

    const setBase = (newBase) => {
      base = newBase;
      const sp = species.find((x) => x.base === base);
      selectedEl.innerHTML = sp
        ? "<b>" + esc(sp.zh) + "</b><br><small>" + esc(sp.en) + " · " + esc(sp.pack) + "</small>"
        : "—";
      $$(".pick-item", listEl).forEach((item) => item.classList.toggle("active", item.dataset.base === base));
      refreshTanks();
      refreshPickImg();
    };

    const applyFilter = () => {
      const q = searchEl.value.trim().toLowerCase();
      const pack = packEl.value;
      let firstVisible = null;
      $$(".pick-item", listEl).forEach((item) => {
        const sp = species.find((x) => x.base === item.dataset.base);
        const hay = sp ? [sp.zh, sp.en, sp.base, sp.pack].join(" ").toLowerCase() : "";
        const packOk = !pack || (sp && sp.pack === pack);
        const show = packOk && (!q || hay.indexOf(q) >= 0);
        item.style.display = show ? "" : "none";
        if (show && !firstVisible) firstVisible = item.dataset.base;
      });
      // 筛选后当前鱼种不可见时自动选中第一条，鱼缸随之自动过滤
      const stillVisible = firstVisible && $$(".pick-item", listEl)
        .some((i) => i.dataset.base === base && i.style.display !== "none");
      if (!stillVisible) setBase(firstVisible || "");
    };

    listEl.addEventListener("click", (e) => {
      const item = e.target.closest(".pick-item");
      if (item) setBase(item.dataset.base);
    });
    searchEl.addEventListener("input", applyFilter);
    packEl.addEventListener("change", applyFilter);
    $("addColor").addEventListener("change", refreshPickImg);
    $("addStage").addEventListener("change", () => {
      if (Number($("addStage").value) === 2) $("addXp").value = "1000000";
      else $("addXp").value = "0";
    });

    const first = species.find((x) => x.base === base) || species[0];
    setBase(first.base);
  }

  /* ---------------------------------------------------------- 鱼缸 */
  function currentTank() {
    if (!state.data) return null;
    return (state.data.tanks_detail || []).find((t) => t.n === state.tank) || null;
  }

  function renderTankPicker() {
    if (!state.data) return;
    const host = $("tankPicker");
    const tanks = state.data.tanks_detail || [];
    if (!tanks.length) {
      host.innerHTML = '<li><span style="color:var(--ink-faint);font-size:12px">暂无鱼缸数据</span></li>';
      return;
    }
    if (state.tank == null) state.tank = tanks[0].n;
    host.innerHTML = tanks.map((t) =>
      '<li data-tank="' + esc(t.n) + '" class="' + (t.n === state.tank ? "active" : "") + '">' +
        '<span class="tank-no">T' + esc(t.n) + "</span>" +
        '<span class="tank-name">' + esc(t.nickname || "未命名") + "</span>" +
        '<span class="tank-count">' + esc(t.fish) + "/" + esc(t.cap) + "</span>" +
      "</li>").join("");
  }

  function renderTankForm() {
    const t = currentTank();
    if (!t) return;
    $("tankTitle").textContent = "鱼缸 " + t.n + " · " + (t.nickname || "未命名");
    $("tNickname").value = t.nickname || "";
    $("tCap").value = t.cap;
    fillCosmeticSelect($("tPebbles"), PEBBLES, t.pebbles);
    $("tWater").value = String(Number(t.water_type) || 0);
    fillLampSelect($("tLampColor"), t);
    $("tLampEnergy").value = t.lamp_energy;
  }

  // 灯光：7 种游戏内颜色 + 彩虹（lamp_rainbow）
  function fillLampSelect(sel, t) {
    const current = String(t.lamp_color || "").toLowerCase();
    const rows = LIGHTS.map(function (p) {
      return '<option value="' + esc(p[0]) + '">' + esc(p[1]) + "</option>";
    });
    if (current && !LIGHTS.some(function (p) { return p[0].toLowerCase() === current; })) {
      rows.unshift('<option value="' + esc(t.lamp_color) + '">' + esc(t.lamp_color) + "（当前值）</option>");
    }
    rows.push('<option value="' + LAMP_RAINBOW + '">彩虹</option>');
    sel.innerHTML = rows.join("");
    sel.value = t.lamp_rainbow ? LAMP_RAINBOW : (current || LIGHTS[0][0]);
  }

  // 下拉里放游戏里的样式；存档里若有列表外的旧值，补一条「当前值」避免悄悄改掉
  function fillCosmeticSelect(sel, pairs, current) {
    const rows = pairs.map(function (p) {
      return '<option value="' + esc(p[0]) + '">' + esc(p[1]) + "</option>";
    });
    const want = String(current || "").toLowerCase();
    if (want && !pairs.some(function (p) { return p[0].toLowerCase() === want; })) {
      rows.unshift('<option value="' + esc(current) + '">' + esc(current) + "（当前值）</option>");
    }
    sel.innerHTML = rows.join("");
    sel.value = current || pairs[0][0];
  }

  function bindTank() {
    $("tankPicker").addEventListener("click", (e) => {
      const li = e.target.closest("li[data-tank]");
      if (!li) return;
      state.tank = Number(li.dataset.tank);
      renderTankPicker();
      renderTankForm();
    });
    $("tCapToCount").addEventListener("click", () => {
      const t = currentTank();
      if (t) $("tCap").value = String(t.fish);
    });
    $("tankReset").addEventListener("click", renderTankForm);
    $("tankApply").addEventListener("click", async () => {
      const t = currentTank();
      if (!t) { toast("请先选择鱼缸。", "err"); return; }
      const fields = {
        nickname: $("tNickname").value,
        max_num_fishes: $("tCap").value,
        pebbles: $("tPebbles").value,
        water_type: $("tWater").value,
        lamp_energy: $("tLampEnergy").value
      };
      const lamp = $("tLampColor").value;
      if (lamp === LAMP_RAINBOW) {
        fields.lamp_rainbow = true;
      } else {
        fields.lamp_color = lamp;
        fields.lamp_rainbow = false;
      }
      await act("tank.update", { tank: t.n, fields: fields });
    });
    $("tankExpandAll").addEventListener("click", async () => {
      const ok = await confirmDialog("扩容全部鱼缸", "确定把所有鱼缸的容量都增加 50 吗？", "扩容", false);
      if (ok) await act("tank.expand_all", { delta: 50 });
    });
  }

  /* ---------------------------------------------------------- 图鉴 */
  function renderCodexFilterOptions() {
    const d = state.data;
    if (!d) return;
    fillSelect($("cPack"), packPairs());
  }

  const CODEX_COLORS = [
    { v: "notin", label: "未收录" },
    { v: "notgrown", label: "未养成" },
    { v: "0", label: "普通" },
    { v: "1", label: "彩色" },
    { v: "2", label: "金色" },
    { v: "3", label: "彩虹" },
  ];

  function codexMatchesColors(sp) {
    if (!state.codexColors.size) return true;
    const owned = new Set((sp.variants || []).filter((v) => v >= 0));
    for (const c of state.codexColors) {        // 多选之间是「或」
      if (c === "notin" && !sp.in_stats) return true;
      if (c === "notgrown" && sp.in_stats && !owned.size) return true;
      if (/^\d$/.test(c) && owned.has(Number(c))) return true;
    }
    return false;
  }

  function codexFiltered() {
    const d = state.data;
    if (!d || !d.species) return [];
    const pack = $("cPack").value;
    const rarity = $("cRarity").value;
    const q = String($("cSearch").value || "").trim().toLowerCase();
    return d.species.filter((sp) => {
      if (pack !== "" && sp.pack !== pack) return false;
      if (rarity !== "" && String(sp.rarity) !== rarity) return false;
      if (!codexMatchesColors(sp)) return false;
      if (q) {
        const hay = [sp.zh, sp.en, sp.base, sp.pack].join(" ").toLowerCase();
        if (hay.indexOf(q) < 0) return false;
      }
      return true;
    });
  }

  function codexSorted(rows) {
    const key = state.codexSortKey;
    if (!key) return rows;
    const dir = state.codexSortDesc ? -1 : 1;
    const out = rows.slice();
    out.sort((a, b) => {
      if (key === "rarity") return dir * ((a.rarity - b.rarity) || zhCollator.compare(a.zh, b.zh));
      if (key === "score") return dir * ((a.score - b.score) || zhCollator.compare(a.zh, b.zh));
      if (key === "zh") return dir * zhCollator.compare(a.zh, b.zh);
      if (key === "en") return dir * String(a.en).localeCompare(String(b.en));
      if (key === "pack") return dir * (zhCollator.compare(a.pack, b.pack) || zhCollator.compare(a.zh, b.zh));
      return 0;
    });
    return out;
  }

  function renderColorMenu() {
    const menu = $("cColorMenu");
    if (!menu) return;
    menu.innerHTML = CODEX_COLORS.map((o) =>
      '<label class="ms-item"><input type="checkbox" value="' + o.v + '"' +
        (state.codexColors.has(o.v) ? " checked" : "") + "> <span>" + esc(o.label) + "</span></label>").join("");
    $$("input", menu).forEach((cb) => {
      cb.addEventListener("change", () => {
        if (cb.checked) state.codexColors.add(cb.value);
        else state.codexColors.delete(cb.value);
        syncColorToggle();
        state.codexSel.clear();
        state.codexLast = -1;
        renderCodex();
      });
    });
    syncColorToggle();
  }

  function syncColorToggle() {
    const btn = $("cColorToggle");
    if (!btn) return;
    const n = state.codexColors.size;
    if (!n) btn.textContent = "全部色彩";
    else if (n === 1) {
      const only = Array.from(state.codexColors)[0];
      const hit = CODEX_COLORS.find((o) => o.v === only);
      btn.textContent = hit ? hit.label : "已选 1 项";
    } else btn.textContent = "已选 " + n + " 项";
  }


  function renderCodex() {
    const d = state.data;
    if (!d) return;
    const rows = codexSorted(codexFiltered());
    state.codexRows = rows;
    const body = $("codexBody");
    if (!rows.length) {
      body.innerHTML = '<tr class="empty-row"><td colspan="5">没有匹配的物种。</td></tr>';
    } else {
      body.innerHTML = rows.map((sp, idx) => {
        const selected = state.codexSel.has(sp.en);
        const variants = (sp.variants || []).filter((v) => v >= 0);
        // 三态：有养成过任一形态 -> 只列形态；有物种键但没养成 -> 未养成；连键都没有 -> 未收录
        const stateCell = variants.length
          ? variants.map((v) => '<span class="color-' + v + '">' + esc(COLOR[v] || v) + "</span>").join(" · ")
          : (sp.in_stats ? '<span class="stage-baby">未养成</span>'
                        : '<span class="tag rarity-0">未收录</span>');
        return '<tr data-en="' + esc(sp.en) + '" data-idx="' + idx + '" class="' +
          (selected ? "selected" : "") + '">' +
          '<td><span class="cell-zh">' + esc(sp.zh) + "</span></td>" +
          '<td class="cell-mono">' + esc(sp.en) + "</td>" +
          "<td>" + esc(sp.pack) + "</td>" +
          '<td><span class="tag rarity-' + esc(sp.rarity) + '">' + esc(RARITY[sp.rarity] || sp.rarity) + "</span></td>" +
          "<td>" + stateCell + "</td>" +
          "</tr>";
      }).join("");
    }
    const m = d.meta || {};
    $("codexStatus").textContent = "已养成 " + (m.species_unlocked || 0) + " / " +
      (m.species_total || 182) + " 种 · 抓到过 " +
      ((d.species || []).filter((s) => s.in_stats).length) + " 种";
    updateCodexSelectionUI();
    $$("#codexTable th[data-sort]").forEach((th) => {
      th.classList.toggle("sorted-asc", state.codexSortKey === th.dataset.sort && !state.codexSortDesc);
      th.classList.toggle("sorted-desc", state.codexSortKey === th.dataset.sort && state.codexSortDesc);
    });
    $("codexCount") && ($("codexCount").textContent = String(rows.length));
  }

  function updateCodexSelectionUI() {
    const rows = state.codexRows;
    $$("#codexBody tr[data-en]").forEach((tr) => {
      tr.classList.toggle("selected", state.codexSel.has(tr.dataset.en));
    });
    const shown = rows.length;
    const sel = rows.reduce((n, sp) => n + (state.codexSel.has(sp.en) ? 1 : 0), 0);
    $("codexSelInfo").textContent = "共 " + shown + " 条 · 已选 " + sel + " 条";
    const box = $("codexSelectAll");
    box.checked = shown > 0 && sel === shown;
    box.indeterminate = sel > 0 && sel < shown;
  }

  function selectedSpecies() {
    if (!state.data || !state.data.species) return [];
    return state.data.species.filter((sp) => state.codexSel.has(sp.en));
  }

  function bindCollection() {
    $("cPack").addEventListener("change", () => { state.codexSel.clear(); state.codexLast = -1; renderCodex(); });
    $("cRarity").addEventListener("change", () => { state.codexSel.clear(); state.codexLast = -1; renderCodex(); });
    renderColorMenu();
    $("cColorToggle").addEventListener("click", (e) => {
      e.stopPropagation();
      const menu = $("cColorMenu");
      menu.hidden = !menu.hidden;
    });
    document.addEventListener("click", (e) => {
      const menu = $("cColorMenu");
      if (menu && !menu.hidden && !e.target.closest("#cColorWrap")) menu.hidden = true;
    });
    $$("#codexTable th[data-sort]").forEach((th) => {
      th.addEventListener("click", () => {
        const key = th.dataset.sort;
        if (state.codexSortKey === key) state.codexSortDesc = !state.codexSortDesc;
        else { state.codexSortKey = key; state.codexSortDesc = true; }
        renderCodex();
      });
    });
    $("cSearch").addEventListener("input", debounce(() => {
      state.codexSel.clear();
      state.codexLast = -1;
      renderCodex();
    }, 140));
    $("codexReset").addEventListener("click", () => {
      $("cPack").value = "";
      $("cRarity").value = "";
      $("cSearch").value = "";
      state.codexColors.clear();
      state.codexSortKey = "";
      state.codexSortDesc = true;
      state.codexSel.clear();
      state.codexLast = -1;
      renderColorMenu();
      renderCodex();
    });
    $("codexBody").addEventListener("click", (e) => {
      const tr = e.target.closest("tr[data-en]");
      if (!tr) return;
      const idx = Number(tr.dataset.idx);
      if (e.shiftKey && state.codexLast >= 0) {
        const a = Math.min(state.codexLast, idx);
        const b = Math.max(state.codexLast, idx);
        if (!(e.ctrlKey || e.metaKey)) state.codexSel.clear();
        for (let i = a; i <= b && i < state.codexRows.length; i++) state.codexSel.add(state.codexRows[i].en);
      } else if (e.ctrlKey || e.metaKey) {
        if (state.codexSel.has(tr.dataset.en)) state.codexSel.delete(tr.dataset.en);
        else state.codexSel.add(tr.dataset.en);
      } else {
        state.codexSel = new Set([tr.dataset.en]);
      }
      state.codexLast = idx;
      updateCodexSelectionUI();
    });
    $("codexBody").addEventListener("dblclick", (e) => {
      const tr = e.target.closest("tr[data-en]");
      if (!tr) return;
      state.codexSel = new Set([tr.dataset.en]);
      updateCodexSelectionUI();
      openVariantDialog();
    });
    $("codexSelectAll").addEventListener("change", () => {
      if ($("codexSelectAll").checked) state.codexRows.forEach((sp) => state.codexSel.add(sp.en));
      else state.codexRows.forEach((sp) => state.codexSel.delete(sp.en));
      updateCodexSelectionUI();
    });
    $("codexVariant").addEventListener("click", openVariantDialog);
    $("codexUnlock").addEventListener("click", async () => {
      const names = selectedSpecies().map((s) => s.en);
      if (!names.length) { toast("请先选择物种。", "err"); return; }
      await act("species.set", { names: names, mode: "unlock" });
    });
    $("codexClear").addEventListener("click", async () => {
      const names = selectedSpecies().map((s) => s.en);
      if (!names.length) { toast("请先选择物种。", "err"); return; }
      const ok = await confirmDialog("设为未养成", "确定把选中的 " + names.length +
        " 个物种设为未养成吗？这只会影响图鉴记录。", "设为未养成", true);
      if (ok) await act("species.set", { names: names, mode: "clear" });
    });
    $("codexRemove").addEventListener("click", async () => {
      const names = selectedSpecies().map((s) => s.en);
      if (!names.length) { toast("请先选择物种。", "err"); return; }
      const ok = await confirmDialog("设为未收录",
        "确定把选中的 " + names.length + " 个物种从图鉴里删掉吗？删掉后连「抓到过但没养成」都不再显示，" +
        "游戏下次再抓到会重新建条目。此操作会立即写入存档。", "设为未收录", true);
      if (ok) await act("species.set", { names: names, mode: "remove" });
    });
    $("codexUnlockAll").addEventListener("click", () => {
      openModal({
        eyebrow: "UNLOCK ALL",
        title: "一键解锁全部图鉴",
        sub: "会改写 182 个物种的图鉴记录，且没有撤销按钮",
        html: '<p class="hint" style="margin-left:0;margin-right:0">执行后，每个物种的普通 / 彩色 / 金色 / 彩虹全部标记为已发现，' +
              "游戏里的图鉴会一次性点亮。想反悔只能逐个物种用「设为未养成 / 设为未收录」改回去。</p>" +
              '<label class="check" style="margin-top:10px"><input type="checkbox" id="unlockAck"> ' +
              "我确认要解锁全部 182 个物种</label>",
        width: "min(520px, 100%)",
        buttons: [
          { text: "取消", cls: "ghost" },
          {
            text: "全部解锁", cls: "primary",
            onClick: async () => {
              if (!$("unlockAck").checked) { toast("请先勾选确认。", "err"); return; }
              const res = await act("species.unlock_all", {});
              if (res) closeModal();
            }
          }
        ]
      });
    });
  }

  function openVariantDialog() {
    const targets = selectedSpecies();
    if (!targets.length) { toast("请先选择物种。", "err"); return; }
    const sp = targets[0];
    const vals = new Set(sp.variants || []);
    const cards = COLOR.map((label, i) =>
      '<label class="variant-card ' + (vals.has(i) ? "selected" : "") + '" data-color="' + i + '">' +
        imageTag(sp.base, i, label) +
        "<b>" + esc(label) + "</b><small>" + esc(COLOR_KEYS[i]) + "</small>" +
        '<input type="checkbox" class="vc" data-value="' + i + '"' + (vals.has(i) ? " checked" : "") + ">" +
      "</label>").join("");
    const html =
      '<div class="variant-cards" id="vcCards">' + cards + "</div>" +
      '<label class="check" style="margin-top:12px"><input type="checkbox" id="vcMissing" data-value="-1"' +
        (vals.has(-1) ? " checked" : "") + "> 未养成（-1）</label>" +
      '<p class="hint" style="margin-left:0;margin-right:0">' +
        (targets.length > 1 ? "将同时把 " + targets.length + " 个物种设为同一组形态。图只展示首个物种。" :
          "勾选要写入图鉴的形态。未养成（-1）表示抽到过但从未养成，通常与已养成的颜色一起保存。") +
      "</p>";
    openModal({
      eyebrow: "CODEX VARIANT",
      title: "设置图鉴变体",
      sub: sp.zh + " · " + sp.en + " · " + sp.pack + " · " + (RARITY[sp.rarity] || ""),
      html: html,
      width: "min(820px, 100%)",
      buttons: [
        { text: "取消", cls: "ghost" },
        {
          text: "应用变体", cls: "primary",
          onClick: async () => {
            const values = [];
            $$("#vcCards .vc").forEach((cb) => { if (cb.checked) values.push(Number(cb.dataset.value)); });
            if ($("vcMissing").checked) values.push(-1);
            if (!values.length) { toast("至少要选择一个形态。", "err"); return; }
            const res = await act("species.set", {
              names: targets.map((s) => s.en),
              mode: "set",
              values: values
            });
            if (res) closeModal();
          }
        }
      ]
    });
    $$("#vcCards .vc").forEach((cb) => {
      cb.addEventListener("change", () => {
        const card = cb.closest(".variant-card");
        if (card) card.classList.toggle("selected", cb.checked);
      });
    });
  }

  /* ---------------------------------------------------------- 存档 / 备份 */
  function renderArchive() {
    const d = state.data;
    if (!d) return;
    if (document.activeElement !== $("aSaveDir")) $("aSaveDir").value = d.save_dir || "";
    const list = d.backup_list || [];
    if (state.backup && !list.some((b) => b.name === state.backup)) state.backup = null;
    const body = $("backupBody");
    if (!list.length) {
      body.innerHTML = '<tr class="empty-row"><td colspan="4">还没有备份。点击「立即备份」会备份所有可编辑的存档文件。</td></tr>';
    } else {
      body.innerHTML = list.map((b) =>
        '<tr data-name="' + esc(b.name) + '" class="' + (b.name === state.backup ? "selected" : "") + '">' +
          '<td class="cell-mono">' + esc(b.name) + (b.legacy ? "（旧版）" : "") + "</td>" +
          "<td>" + esc(b.time) + "</td>" +
          '<td class="cell-mono">' + esc(b.files) + "</td>" +
          '<td class="cell-mono">' + esc(b.size) + "</td>" +
        "</tr>").join("");
    }
    $("deleteBackup").disabled = !state.backup || !!list.find(b => b.name === state.backup)?.legacy;
    $("backupSelInfo").textContent = state.backup ? "已选：" + state.backup : "未选择备份";
    $("archiveMeta").textContent = "备份 " + list.length + " 份 · " +
      (d.game_running == null ? "游戏状态未知" : d.game_running ? "游戏运行中" : "游戏未运行");
  }

  function bindArchive() {
    $("artPath").addEventListener("click", () => openGamePathDialog("选择本机游戏程序，保存后自动生成鱼图。"));
    $("backupBody").addEventListener("click", (e) => {
      const tr = e.target.closest("tr[data-name]");
      if (!tr) return;
      state.backup = tr.dataset.name;
      renderArchive();
    });
    $("refreshBackups").addEventListener("click", () => loadState(true));
    $("backupNow").addEventListener("click", async () => { await act("backup.create", {}); });
    $("restoreBackup").addEventListener("click", async () => {
      if (!state.backup) { toast("请先选择一个备份。", "err"); return; }
      const ok = await confirmDialog("还原备份", "确定用备份 " + state.backup +
        " 覆盖当前 V7 存档吗？还原前会先自动备份当前存档。", "还原", true);
      if (ok) await act("backup.restore", { name: state.backup });
    });
    $("deleteBackup").addEventListener("click", async () => {
      if (!state.backup) { toast("请先选择一个备份。", "err"); return; }
      const ok = await confirmDialog("删除备份", "确定删除备份 " + state.backup +
        " 吗？该操作不可撤销。", "删除", true);
      if (ok) await act("backup.delete", { name: state.backup });
    });
    $("saveDirApply").addEventListener("click", async () => {
      const dir = String($("aSaveDir").value || "").trim();
      if (!dir) { toast("请填写 V7 存档目录。", "err"); return; }
      await act("config.save", { save_dir: dir });
    });
    $("openSaveDir").addEventListener("click", async () => { await act("open_dir", { which: "save" }); });
    $("openBackupDir").addEventListener("click", async () => { await act("open_dir", { which: "backups" }); });
  }

  /* ---------------------------------------------------------- 弹窗 */
  function closeModal() {
    const root = $("modalRoot");
    if (!root) return;
    root.classList.remove("open");
    root.setAttribute("aria-hidden", "true");
    root.innerHTML = "";
  }

  function openModal(opts) {
    const root = $("modalRoot");
    if (!root) return;
    const buttons = opts.buttons || [];
    const html =
      '<div class="modal-card">' +
        '<div class="modal-head">' +
          "<div>" +
            (opts.eyebrow ? '<span class="eyebrow">' + esc(opts.eyebrow) + "</span>" : "") +
            '<h3 class="modal-title">' + esc(opts.title || "") + "</h3>" +
            (opts.sub ? '<p class="modal-sub">' + esc(opts.sub) + "</p>" : "") +
          "</div>" +
          '<button class="modal-close" id="modalX" aria-label="关闭">×</button>' +
        "</div>" +
        '<div class="modal-body">' + (opts.html || "") + "</div>" +
        '<div class="modal-foot" id="modalFoot"></div>' +
      "</div>";
    root.innerHTML = html;
    root.classList.add("open");
    root.setAttribute("aria-hidden", "false");
    if (opts.width) {
      const card = root.querySelector(".modal-card");
      if (card) card.style.width = opts.width;
    }
    const foot = $("modalFoot");
    buttons.forEach((b) => {
      const btn = document.createElement("button");
      btn.className = b.cls || "ghost";
      btn.textContent = b.text;
      btn.addEventListener("click", async () => {
        if (state.busy) return;
        if (b.onClick) await b.onClick();
        else closeModal();
      });
      foot.appendChild(btn);
    });
    $("modalX").addEventListener("click", closeModal);
    root.onclick = (e) => { if (e.target === root) closeModal(); };
    const first = root.querySelector("input, select, textarea");
    if (first) setTimeout(() => { try { first.focus(); } catch (e) {} }, 40);
  }

  function confirmDialog(title, text, okText, danger) {
    return new Promise((resolve) => {
      let answered = false;
      openModal({
        eyebrow: "CONFIRM",
        title: title,
        html: '<p style="margin:0;color:var(--ink-soft);font-size:13px;line-height:1.75">' + esc(text) + "</p>",
        width: "min(520px, 100%)",
        buttons: [
          { text: "取消", cls: "ghost", onClick: () => { answered = true; closeModal(); resolve(false); } },
          {
            text: okText || "确定", cls: danger ? "primary danger-btn" : "primary",
            onClick: () => { answered = true; closeModal(); resolve(true); }
          }
        ]
      });
      // 遮罩 / × / Esc 关闭时也要 resolve(false)
      const root = $("modalRoot");
      const observer = new MutationObserver(() => {
        if (!root.classList.contains("open")) {
          observer.disconnect();
          if (!answered) resolve(false);
        }
      });
      observer.observe(root, { attributes: true, attributeFilter: ["class"] });
    });
  }

  /* ---------------------------------------------------------- 启动游戏 */
  async function launchGame() {
    if (state.busy) return;
    setBusy(true);
    setStatus("正在启动游戏…");
    try {
      const res = await api("/api/game/launch", {});
      if (res && res.ok) {
        markGameRunning();
        toast(res.message || "已启动游戏", "ok");
        setStatus(res.message || "已启动游戏");
        return;
      }
      if (res && res.need_path) {
        openGamePathDialog(res.error, res.hint);
      } else {
        toast((res && res.error) || "启动游戏失败", "err");
        setStatus((res && res.error) || "启动游戏失败");
      }
    } catch (e) {
      toast("启动游戏失败：" + e.message, "err");
    } finally {
      setBusy(false);
    }
  }

  function markGameRunning() {
    if (!state.data) return;
    state.data.game_running = true;
    renderGamePill();
    syncApplyDisabled();
  }

  function openGamePathDialog(message, hint) {
    const g = (state.data && state.data.game) || {};
    const start = hint || g.path || g.default || "";
    openModal({
      eyebrow: "GAME",
      title: "指定 Chillquarium.exe",
      sub: message || "没找到 Chillquarium.exe，请选择游戏本体。",
      width: "min(660px, 100%)",
      html:
        '<div class="field">' +
          '<label for="gPath">游戏程序路径</label>' +
          '<div class="field-control">' +
            '<input id="gPath" type="text" spellcheck="false" autocomplete="off" value="' + esc(start) + '">' +
            '<button id="gPick" class="mini">浏览…</button>' +
          "</div>" +
          '<p class="hint" style="margin:8px 0 0">游戏本体是 <code>Chillquarium.exe</code>，Steam 一般装在 ' +
            "<code>…\\steamapps\\common\\Chillquarium\\</code> 里。选一次会记住路径，下次直接启动。</p>" +
        "</div>",
      buttons: [
        { text: "取消", cls: "ghost", onClick: () => closeModal() },
        { text: "仅保存路径", cls: "ghost", onClick: () => saveGamePathAndLaunch(false) },
        { text: "保存并启动", cls: "primary", onClick: () => saveGamePathAndLaunch() }
      ]
    });
    const pick = $("gPick");
    if (pick) {
      pick.addEventListener("click", async () => {
        pick.disabled = true;
        pick.textContent = "选择中…";
        try {
          const res = await api("/api/game/pick", { start: $("gPath").value });
          if (res && res.ok) {
            if (res.path) $("gPath").value = res.path;
          } else {
            toast((res && res.error) || "无法打开文件选择框，请手动粘贴路径。", "err");
          }
        } catch (e) {
          toast("无法打开文件选择框：" + e.message, "err");
        } finally {
          pick.disabled = false;
          pick.textContent = "浏览…";
        }
      });
    }
  }

  async function saveGamePathAndLaunch(launch = true) {
    const input = $("gPath");
    const path = String((input && input.value) || "").trim();
    if (!path) { toast("请填写游戏路径。", "err"); return; }
    const saved = await api("/api/game/path", { path: path });
    if (!saved || !saved.ok) {
      toast((saved && saved.error) || "路径无效", "err");
      return;
    }
    if (state.data) {
      state.data.game = Object.assign({}, state.data.game, { path: saved.path, found: true });
    }
    loadManifest();
    if (!launch) {
      closeModal();
      await loadState(true);
      return;
    }
    const res = await api("/api/game/launch", {});
    if (res && res.ok) {
      closeModal();
      markGameRunning();
      toast(res.message || "已启动游戏", "ok");
      setStatus(res.message || "已启动游戏");
    } else {
      toast((res && res.error) || "启动游戏失败", "err");
    }
  }

  function bindGlobals() {
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") {
        const root = $("modalRoot");
        if (root && root.classList.contains("open")) closeModal();
      }
      if ((e.ctrlKey || e.metaKey) && (e.key === "s" || e.key === "S")) {
        e.preventDefault();
        if (!$("modalRoot").classList.contains("open")) saveOverview();
      }
    });
    $("reloadBtn").addEventListener("click", () => loadState(true));
    const launchBtn = $("launchBtn");
    if (launchBtn) launchBtn.addEventListener("click", launchGame);
  }

  /* ---------------------------------------------------------- 启动 */
  document.addEventListener("DOMContentLoaded", boot);
})();