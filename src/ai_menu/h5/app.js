const get = (id) => document.getElementById(id);
const stateLabels = { enough: "充足", low: "少量", empty: "用完" };
const retries = new Map();
const apiBase = "./api/v1";
let inventory;
let menu;
let historyCursor;
let busy = false;

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function notice(text = "", error = false) {
  const node = get("notice");
  node.textContent = text;
  node.hidden = !text;
  node.className = error ? "error" : "";
}

function createIdempotencyKey() {
  const random = globalThis.crypto;
  if (typeof random?.randomUUID === "function") return random.randomUUID();
  if (typeof random?.getRandomValues !== "function") {
    throw new Error("IDEMPOTENCY_KEY_UNAVAILABLE");
  }

  const bytes = random.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  const hex = Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
  return [hex.slice(0, 8), hex.slice(8, 12), hex.slice(12, 16),
    hex.slice(16, 20), hex.slice(20)].join("-");
}

async function api(path, body, day) {
  const headers = { Accept: "application/json" };
  const options = { headers };
  let fingerprint;
  if (body !== undefined) {
    options.method = "POST";
    options.body = JSON.stringify(body);
    fingerprint = JSON.stringify([path, day, options.body]);
    headers["Content-Type"] = "application/json";
    if (path !== "/inventory/parse") {
      if (!retries.has(fingerprint)) retries.set(fingerprint, createIdempotencyKey());
      headers["Idempotency-Key"] = retries.get(fingerprint);
    }
    if (day) headers["X-Menu-Date"] = day;
  }
  let response, result;
  try {
    response = await fetch(apiBase + path, options);
    result = await response.json();
  } catch {
    throw new Error("CONNECTION_FAILED");
  }
  if (response.status < 500 && response.status !== 202) retries.delete(fingerprint);
  if (!response.ok) {
    const error = new Error(result.error?.code || "REQUEST_FAILED");
    error.details = result.error?.details;
    throw error;
  }
  return result;
}

const errors = {
  CONNECTION_FAILED: "连接失败，请检查菜单服务后重试。",
  PREFERENCE_CONFLICT: "家庭偏好已更新，请重新读取后再试。",
  RETAINED_UNAVAILABLE: "要保留的菜已不符合当前条件，请换整套。",
  IDEMPOTENCY_KEY_UNAVAILABLE: "当前浏览器无法生成保存请求编号，请更新浏览器后重试。",
  IMAGE_AI_BUSY: "正在生成另一张食材图片，请稍后重试。",
  IMAGE_AI_UNAVAILABLE: "暂时无法生成食材图片，请稍后重试。",
  INGREDIENT_NOT_FOUND: "找不到这项食材。",
  MENU_JOB_IN_PROGRESS: "已有换菜任务正在处理，请稍后再试。",
  MENU_JOB_NOT_FOUND: "找不到这次换菜任务，请刷新菜单后再试。",
  MENU_JOB_FAILED: "换菜任务处理失败，请重试。",
  IDEMPOTENCY_KEY_REUSED: "提交参数与原请求不同，请刷新后重试。",
  SEASONING_RETAINED_DISH: "有保留菜品不符合主材要求，请换掉该菜或换整套。",
  BLOCKED_RETAINED_DISH: "保留的菜里有你标记不爱吃的菜，请换掉该菜或换整套。",
  OVERLAPPING_RETAINED_INGREDIENTS: "要保留的两道菜用了相同食材，请换掉其中一道或换整套。",
  NO_ALTERNATIVE: "当前库存下没有其他合适的组合。",
  STOCK_VERSION_CONFLICT: "库存已更新，请刷新后重新确认。",
  MENU_REVISION_CONFLICT: "菜单已更新，请刷新后重新操作。",
  MENU_DATE_CHANGED: "日期已切换，请刷新页面。",
  MENU_ALREADY_COOKED: "这份菜单已确认，请刷新页面。",
  INVALID_INPUT: "请检查输入和所选食材。",
  INVENTORY_AI_UNAVAILABLE: "暂时无法识别库存，请检查模型配置或稍后重试。",
  RECIPE_AI_UNAVAILABLE: "暂时无法生成 AI 菜谱，请检查模型配置或稍后重试。",
  WRITE_RETRY_EXHAUSTED: "数据库正忙，请重试。",
};

const inventoryAIReasons = {
  invalid_classification: "无法确定新食材的荤素分类，请核对名称后重试。",
  not_configured: "库存识别模型尚未配置，请填写模型地址和名称后重启后台。",
  upstream_http: "模型服务返回错误",
  timeout: "库存识别请求超时，请稍后重试。",
  connection_failed: "后台无法连接库存识别模型，请检查模型服务和网络。",
  invalid_response: "模型返回了无法读取的库存结果，请重试。",
  insufficient_quota: "模型服务额度不足，请检查 API 账单。",
};

const recipeAIReasons = {
  ...inventoryAIReasons,
  not_configured: "菜谱模型尚未配置，请填写模型地址和名称后重启后台。",
  timeout: "生成 AI 菜谱超时，请稍后重试。",
  connection_failed: "后台无法连接菜谱模型，请检查模型服务和网络。",
  invalid_response: "菜谱模型返回的结果格式有误，请重试。",
  invalid_candidates: "模型返回的菜谱未通过用料或格式校验，请重试。",
  invalid_supplements: "模型返回的补充食材格式有误，请重试。",
  supplement_unavailable: "当前库存较少，但没有可用的补充食材建议，请先登记可购买的食材。",
};

async function run(action, trigger, { exclusive = true } = {}) {
  if (exclusive && busy) return;
  if (exclusive) busy = true;
  if (trigger) trigger.disabled = true;
  notice();
  try {
    await action();
  } catch (error) {
    if (error.message === "IMAGE_AI_UNAVAILABLE") {
      const { reason, upstream_status: status } = error.details || {};
      const details = {
        not_configured: "请先在 image_ai 中配置图片模型并重启后台。",
        timeout: "生成图片超时，请稍后重试。",
        storage_failed: "后台无法保存生成的图片。",
        connection_failed: "后台无法连接图片模型服务。",
        invalid_response: "图片模型返回的数据无法读取。",
      };
      notice(status ? `图片模型返回 HTTP ${status}。`
        : details[reason] || errors.IMAGE_AI_UNAVAILABLE, true);
      return;
    }
    if (error.message === "INVENTORY_AI_UNAVAILABLE" || error.message === "RECIPE_AI_UNAVAILABLE") {
      const reasons = error.message === "RECIPE_AI_UNAVAILABLE" ? recipeAIReasons : inventoryAIReasons;
      const { reason, upstream_status: status } = error.details || {};
      const detail = reason === "upstream_http" && Number.isInteger(status)
        ? `模型服务返回 HTTP ${status}，请检查模型配置或稍后重试。`
        : reasons[reason];
      notice(detail || errors[error.message], true);
      return;
    }
    if (error.details?.missing?.length) {
      notice("暂时配不齐，看看家里有没有这些食材或调料：" + error.details.missing.join("、"), true);
      return;
    }
    notice(errors[error.message] || "操作未完成，请检查后台是否运行，然后重试。", true);
  } finally {
    if (trigger) trigger.disabled = false;
    if (exclusive) busy = false;
  }
}

function localButton(text, action, className) {
  const node = element("button", text, className);
  node.type = "button";
  node.addEventListener("click", action);
  return node;
}

function button(text, action, className, options) {
  const node = element("button", text, className);
  node.type = "button";
  node.addEventListener("click", () => run(action, node, options));
  return node;
}

function field(text, control) {
  const label = element("label", text);
  label.append(control);
  return label;
}

function select(options, selected) {
  const node = element("select");
  for (const [value, label] of Object.entries(options)) {
    const option = element("option", label);
    option.value = value;
    node.append(option);
  }
  node.value = selected;
  return node;
}

function textInput(value = "") {
  const node = element("input");
  node.type = "text";
  node.maxLength = 200;
  node.value = value;
  return node;
}

function checkbox(checked = false) {
  const node = element("input");
  node.type = "checkbox";
  node.checked = checked;
  return node;
}

function stockEditor(container, initial = {}) {
  const status = select(stateLabels, initial.state || "enough");
  const note = textInput(initial.note || "");
  const prioritize = checkbox(initial.prioritize);
  const noteLabel = field("备注", note);
  const prioritizeLabel = field("优先使用 ", prioritize);
  function update() {
    noteLabel.hidden = prioritizeLabel.hidden = status.value === "empty";
  }
  status.addEventListener("change", update);
  update();
  container.append(field("库存状态", status), noteLabel, prioritizeLabel);
  return () => ({
    state: status.value,
    note: status.value === "empty" ? null : note.value.trim() || null,
    prioritize: status.value !== "empty" && prioritize.checked,
  });
}

const stockPhotos = new Map([
  ["番茄", 0], ["土豆", 1], ["生菜", 2], ["牛肉", 3], ["羊肉", 4],
  ["鸡肉", 5], ["平菇", 6], ["虾仁", 7], ["西兰花", 8],
]);
const stockPageSize = 12;
let stockLimit = stockPageSize;

const generatedImageIds = new Set();

function ingredientThumbnail(item) {
  const id = item.ingredient_id ?? item.id;
  const photoIndex = stockPhotos.get(item.name);
  const thumbnail = element("span", undefined, "stock-thumbnail");
  thumbnail.dataset.ingredientImage = id;
  thumbnail.setAttribute("aria-hidden", "true");
  if (generatedImageIds.has(id)) {
    const photo = element("img");
    photo.alt = "";
    photo.loading = "lazy";
    photo.src = `${apiBase}/ingredient-images/${id}`;
    const fallback = item.name.slice(0, 3);
    photo.addEventListener("error", () => { thumbnail.textContent = fallback; }, { once: true });
    thumbnail.append(photo);
  } else if (photoIndex !== undefined) {
    thumbnail.classList.add("stock-photo");
    thumbnail.style.backgroundPosition = `${(photoIndex % 3) * 50}% ${Math.floor(photoIndex / 3) * 50}%`;
  } else {
    thumbnail.textContent = item.name.slice(0, 3);
  }
  return thumbnail;
}

function ingredientStrip(items, limit) {
  const unique = [...new Map(items.map((item) => [item.ingredient_id, item])).values()];
  const list = element("ul", undefined, "ingredient-strip");
  for (const item of unique.slice(0, limit)) {
    const chip = element("li");
    chip.append(ingredientThumbnail(item), element("span", item.name));
    list.append(chip);
  }
  return list;
}

const pendingIngredientImages = new Set();
let imageProgressCollapsed = false;

function updateImageProgressVisibility() {
  const hasPending = pendingIngredientImages.size > 0;
  const progress = get("image-progress");
  const show = get("image-progress-show");
  const focusInProgress = progress.contains(document.activeElement);
  progress.hidden = !hasPending || imageProgressCollapsed;
  show.hidden = !hasPending || !imageProgressCollapsed;
  if (!hasPending && (focusInProgress || document.activeElement === show)) {
    get("stock-title").focus();
  }
}

function updateIngredientImage(item) {
  generatedImageIds.add(item.id);
  for (const thumbnail of document.querySelectorAll(`[data-ingredient-image="${item.id}"]`)) {
    thumbnail.replaceWith(ingredientThumbnail(item));
  }
}

async function refreshImageProgress() {
  const refresh = get("image-progress-refresh");
  const error = get("image-progress-error");
  if (refresh.disabled) return;
  refresh.disabled = true;
  refresh.textContent = "刷新中…";
  error.hidden = true;
  try {
    const { ids } = await api("/ingredient-images");
    const ingredients = new Map(inventory.items.map(({ ingredient }) => [ingredient.id, ingredient]));
    for (const id of ids) {
      if (generatedImageIds.has(id)) continue;
      const item = ingredients.get(id);
      if (item) updateIngredientImage(item);
      else generatedImageIds.add(id);
    }
    renderStockCards();
  } catch {
    error.hidden = pendingIngredientImages.size === 0;
  } finally {
    refresh.disabled = false;
    refresh.textContent = "刷新进度";
  }
}

async function generateIngredientImage(item) {
  if (pendingIngredientImages.has(item.id)) return;
  const list = get("image-progress-list");
  const row = element("li", undefined, "task-progress-row");
  row.dataset.status = "running";
  row.append(element("span", item.name), element("span", "执行中", "task-progress-state"));
  pendingIngredientImages.add(item.id);
  imageProgressCollapsed = false;
  get("image-progress-error").hidden = true;
  list.append(row);
  updateImageProgressVisibility();

  try {
    await api(`/ingredient-images/${item.id}`, {});
    updateIngredientImage(item);
    notice(`已添加「${item.name}」的图片。`);
  } finally {
    pendingIngredientImages.delete(item.id);
    row.remove();
    updateImageProgressVisibility();
    renderStockCards();
  }
}

function renderStockCards() {
  const query = get("stock-search").value.trim().normalize("NFKC").toLowerCase();
  const filter = document.querySelector('input[name="stock-state"]:checked').value;
  const matches = inventory.items.filter(({ ingredient, state }) =>
    ingredient.name.normalize("NFKC").toLowerCase().includes(query)
    && (filter === "all" || (state || "unrecorded") === filter));
  const list = get("inventory");
  list.replaceChildren();
  for (const item of matches.slice(0, stockLimit)) {
    const row = element("li", undefined, "stock-card");
    const thumbnail = ingredientThumbnail(item.ingredient);
    const details = element("div", undefined, "stock-details");
    const status = item.state || "unrecorded";
    details.append(element("strong", item.ingredient.name),
      element("span", stateLabels[status] || "未录入", `stock-state stock-state-${status}`));
    if (item.note) details.append(element("div", item.note, "stock-note muted"));
    if (item.prioritize) details.append(element("span", "优先使用", "stock-priority"));
    if (!stockPhotos.has(item.ingredient.name) && !generatedImageIds.has(item.ingredient.id)) {
      const imageButton = button("AI 生成图片", () => generateIngredientImage(item.ingredient),
        "secondary image-action", { exclusive: false });
      imageButton.disabled = pendingIngredientImages.has(item.ingredient.id);
      details.append(imageButton);
    }
    const deleteButton = button("×", async () => {
      if (!window.confirm(`确定删除「${item.ingredient.name}」？再次录入可恢复。`)) return;
      inventory = await api(`/ingredients/${item.ingredient.id}/delete`, {
        stock_version: inventory.stock_version,
      });
      get("preview").replaceChildren();
      renderInventory();
      notice("食材已删除。");
      renderMenuStockNotice();
    }, "delete-action");
    deleteButton.setAttribute("aria-label", `删除${item.ingredient.name}`);
    deleteButton.title = `删除${item.ingredient.name}`;
    const edit = localButton("调整", () => openManual(item.ingredient.id), "text-action");
    edit.setAttribute("aria-label", `调整${item.ingredient.name}`);
    row.append(thumbnail, details, edit, deleteButton);
    list.append(row);
  }
  get("stock-count").textContent = `共 ${matches.length} 项食材`;
  get("stock-empty").hidden = matches.length !== 0;
  get("stock-more").hidden = matches.length <= stockLimit;
}

function resetStockFilter() {
  stockLimit = stockPageSize;
  if (inventory) renderStockCards();
}

function openManual(id) {
  const manual = get("manual");
  manual.open = true;
  const choice = manual.querySelector("select");
  if (choice && id != null) {
    choice.value = String(id);
    choice.dispatchEvent(new Event("change"));
  }
  (choice || manual.querySelector("summary")).focus();
  manual.scrollIntoView({ block: "start" });
}

get("open-manual").addEventListener("click", () => openManual());

function renderInventory() {
  renderStockCards();
  const form = get("manual-form");
  form.replaceChildren();

  const choice = select(Object.fromEntries(inventory.items.map(
    (item) => [item.ingredient.id, item.ingredient.name],
  ).concat([["new", "新增食材…"]])), inventory.items[0]?.ingredient.id ?? "new");
  const editor = element("div");
  let read;
  function choose() {
    editor.replaceChildren();
    if (choice.value === "new") {
      const name = textInput();
      name.maxLength = 40;
      editor.append(field("新食材名称", name));
      const readStock = stockEditor(editor);
      read = () => ({ ingredient_name: name.value.trim(), ...readStock() });
    } else {
      const item = inventory.items.find((item) => item.ingredient.id === Number(choice.value));
      const readStock = stockEditor(editor, item);
      read = () => ({ ingredient_id: item.ingredient.id, ...readStock() });
    }
  }
  choice.addEventListener("change", choose);
  choose();
  form.append(field("食材", choice), editor, button("保存库存", () => saveStock(
    inventory.stock_version, [read()],
  )));
}

async function saveStock(stockVersion, items) {
  inventory = await api("/inventory/confirm", { stock_version: stockVersion, items });
  get("preview").replaceChildren();
  renderInventory();
  notice("库存已更新。");
  renderMenuStockNotice();
}

function renderPreview(preview) {
  const panel = element("div", undefined, "panel");
  panel.append(element("h2", "确认库存变更"));
  const names = new Map((inventory?.items ?? []).map(({ ingredient }) => [ingredient.id, ingredient.name]));
  const readers = [];
  for (const item of preview.items) {
    const isNew = item.ingredient_id == null;
    const name = isNew ? item.ingredient_name
      : preview.ingredient_names?.[item.ingredient_id] || names.get(item.ingredient_id);
    if (!name?.trim()) {
      panel.append(element("p", "有食材名称无法读取，请重新识别后再确认。", "error"));
      displayPreview(panel);
      return;
    }
    const row = element("fieldset");
    const newName = isNew ? textInput(name) : null;
    if (newName) newName.maxLength = 40;
    row.append(element("legend", isNew ? "新增食材" : name));
    if (newName) row.append(field("食材名称", newName));
    const read = stockEditor(row, item);
    panel.append(row);
    readers.push(() => ({
      ...(newName ? { ingredient_name: newName.value.trim() } : { ingredient_id: item.ingredient_id }),
      ...read(),
    }));
  }
  let ignore;
  if (preview.unresolved.length) {
    panel.append(element("p", "以下内容需要手动处理："));
    const unresolved = element("ul");
    for (const item of preview.unresolved) unresolved.append(element("li", item.text + " · " + item.reason));
    panel.append(unresolved);
    if (readers.length) {
      ignore = checkbox();
      panel.append(field("只保存已识别项 ", ignore));
    } else {
      const manual = element("a", "手动调整库存");
      manual.href = "#manual";
      manual.addEventListener("click", () => { get("manual").open = true; });
      panel.append(manual);
    }
  }
  if (readers.length) {
    const save = button("确认录入", async () => {
      await saveStock(preview.stock_version, readers.map((read) => read()));
      get("stock-text").value = "";
    });
    if (ignore) {
      save.disabled = true;
      ignore.addEventListener("change", () => { save.disabled = !ignore.checked; });
    }
    panel.append(save);
  }
  displayPreview(panel);
}

function displayPreview(panel) {
  panel.append(localButton("返回修改", () => {
    get("preview").replaceChildren();
    get("stock-text").focus();
  }, "secondary"));
  get("preview").replaceChildren(panel);
}

let menuEpoch = 0;
let localJobId;
let retryMenu;
let shoppingEnabled = false;

function showMenuFailure(error, retry) {
  const missing = error.details?.missing;
  const detail = missing?.length ? "请核对" + missing.join("、") + "。" : "";
  showTaskResult((errors[error.message] || "操作失败，请重试。") + detail, localJobId);
  retryMenu = retry;
  get("menu-retry").hidden = !retry;
}

async function menuOperation(label, success, request) {
  const pending = get("menu-operation");
  const controls = [...get("menu").querySelectorAll("button:enabled")];
  menuEpoch++;
  controls.forEach((node) => { node.disabled = true; });
  retryMenu = null;
  get("menu-retry").hidden = true;
  get("menu-operation-label").textContent = label;
  pending.hidden = false;
  showTaskResult("");
  if (taskProgressVisible()) get("task-progress").scrollIntoView({ block: "nearest" });
  try {
    const updated = await request();
    menu = updated;
    renderMenu();
    const message = menu.status === "insufficient"
      ? "已重新核对库存，仍凑不齐三道菜。" + (menu.diagnostics?.missing?.length
        ? "请核对" + menu.diagnostics.missing.join("、") + "。" : "")
      : menu.status === "cooked" ? "今天的菜已确认。" : success;
    showTaskResult(message, localJobId);
  } catch (error) {
    const retryable = ["CONNECTION_FAILED", "WRITE_RETRY_EXHAUSTED", "MENU_JOB_IN_PROGRESS",
      "REQUEST_FAILED", "MENU_JOB_FAILED"].includes(error.message);
    showMenuFailure(error, retryable ? () => menuOperation(label, success, request) : null);
    if (menu?.status === "not_generated") get("menu").textContent = "暂未生成今日菜单。";
  } finally {
    menuEpoch++;
    localJobId = undefined;
    pending.hidden = true;
    controls.forEach((node) => { node.disabled = false; });
    updateTaskProgressVisibility();
  }
}

function generateMenu() {
  const day = menu.menu_date;
  return menuOperation("正在生成菜单…", "已生成新菜单。", () => api("/menus/today/generate", {}, day));
}

async function refreshMenu() {
  menu = await api("/menus/today");
  if (menu.status === "not_generated") return generateMenu();
  renderMenu();
}

function currentStockVersion() {
  return Math.max(menu.current_stock_version, inventory?.stock_version ?? 0);
}

function renderMenuStockNotice() {
  const stale = menu && menu.status !== "not_generated" && menu.status !== "cooked"
    && menu.stock_version !== currentStockVersion();
  get("menu-stock-notice").hidden = !stale;
}

function revision() {
  return { revision: menu.revision, stock_version: currentStockVersion() };
}

async function replace(scope, slot) {
  const path = "/menus/today/replace";
  const body = { ...revision(), scope, slot };
  const day = menu.menu_date;
  const one = scope === "one";
  return menuOperation(one ? "正在换一道菜…" : "正在更换整套菜单…",
    one ? "已换一道菜。" : "已更换整套菜单。", () => requestReplacement(path, body, day));
}

async function requestReplacement(path, body, day) {
  const fingerprint = JSON.stringify([path, day, JSON.stringify(body)]);
  const submitted = api(path, body, day);
  localJobId = retries.get(fingerprint);
  let job = await submitted;
  while (job.status === "queued" || job.status === "running") {
    await new Promise((resolve) => setTimeout(resolve, 1000));
    try {
      job = await api(path + "/" + job.job_id);
    } catch (error) {
      if (error.message === "MENU_JOB_NOT_FOUND") retries.delete(fingerprint);
      throw error;
    }
  }
  retries.delete(fingerprint);
  if (job.status === "failed") {
    const error = new Error(job.error.code);
    error.details = job.error.details;
    throw error;
  }
  return job.menu;
}

let dishBlocklistRequest = 0;

function renderDishBlocklist(names) {
  const list = get("dish-blocklist-names");
  const restoreFocus = list.contains(document.activeElement);
  list.replaceChildren();
  for (const name of names) {
    const row = element("li");
    const remove = button("移除", () => changeDishBlocklist(name, false), "secondary");
    remove.setAttribute("aria-label", `从不爱吃的菜中移除「${name}」`);
    row.append(element("span", name), remove);
    list.append(row);
  }
  if (restoreFocus) get("dish-blocklist").querySelector("summary").focus();
  get("dish-blocklist-status").textContent = names.length ? "" : "还没有标记不爱吃的菜。";
}

async function loadDishBlocklist() {
  const request = ++dishBlocklistRequest;
  const status = get("dish-blocklist-status");
  status.textContent = "正在读取不爱吃的菜…";
  try {
    const { names } = await api("/dish-blocklist");
    if (request === dishBlocklistRequest) renderDishBlocklist(names);
  } catch {
    if (request === dishBlocklistRequest) status.textContent = "不爱吃的菜读取失败，请重新展开后重试。";
  }
}

async function changeDishBlocklist(name, blocked) {
  const { names } = await api("/dish-blocklist", { name, blocked });
  dishBlocklistRequest++;
  renderDishBlocklist(names);
  notice(blocked ? `已将「${name}」标记为不爱吃。` : `已从不爱吃的菜中移除「${name}」。`);
}

function stopRecommendingButton(name) {
  const control = button("不再推荐", () => changeDishBlocklist(name, true), "secondary");
  control.setAttribute("aria-label", `不再推荐「${name}」`);
  return control;
}

function dishLabel(dish) {
  return dish.name + (dish.trial ? "（尝鲜）" : "");
}

function dishCard(dish) {
  const card = element("article", undefined, "dish-card");
  const heading = element("div", undefined, "dish-heading");
  heading.append(element("h2", dishLabel(dish)), element("p", `约 ${dish.minutes} 分钟`, "dish-time"));
  const ordered = [...dish.ingredients].sort((a, b) => Number(b.role === "main") - Number(a.role === "main"));
  const main = ordered.filter(item => item.role === "main");
  const candidates = main.length ? main : ordered;
  const cover = candidates.find(item => generatedImageIds.has(item.ingredient_id) || stockPhotos.has(item.name))
    ?? candidates[0];
  if (cover) card.append(ingredientThumbnail(cover));
  card.append(heading);

  const details = element("div", undefined, "recipe");
  details.id = `recipe-${dish.slot}`;
  details.hidden = true;
  const ingredients = element("ul");
  for (const item of ordered) ingredients.append(element("li", `${item.name} ${item.amount_hint}`));
  const steps = element("ol");
  for (const step of dish.instructions) steps.append(element("li", step));
  details.append(ingredients, steps);
  const expand = localButton("食材和做法", () => {
    details.hidden = !details.hidden;
    expand.setAttribute("aria-expanded", String(!details.hidden));
    expand.textContent = details.hidden ? "食材和做法" : "收起做法";
  }, "text-action");
  expand.setAttribute("aria-controls", details.id);
  expand.setAttribute("aria-expanded", "false");
  const actions = element("div", undefined, "dish-actions");
  actions.append(expand);
  if (menu.status === "ready") {
    const replaceDish = button("换这道", () => replace("one", dish.slot), "text-action");
    replaceDish.setAttribute("aria-label", `换掉「${dish.name}」`);
    actions.append(replaceDish);
  }
  const more = element("details", undefined, "dish-more");
  const summary = element("summary", "更多");
  summary.setAttribute("aria-label", `${dish.name}的更多操作`);
  more.append(summary, stopRecommendingButton(dish.name));
  actions.append(more);
  card.append(actions, details);
  return card;
}

function renderPreferences(prefs) {
  shoppingEnabled = prefs.shopping;
  if (get("buy-hint")) get("buy-hint").hidden = shoppingEnabled;
  get("family-mode").textContent = prefs.shopping ? "允许补买 · 最多两种" : "只用现有";
  const editor = get("family-editor");
  const mode = select({ stock: "只用现有", shop: "允许补买，最多两种" }, prefs.shopping ? "shop" : "stock");
  const pantry = element("div", undefined, "pantry-options");
  const boxes = prefs.options.map((name) => {
    const box = checkbox(prefs.pantry.includes(name));
    pantry.append(field(name, box));
    return [name, box];
  });
  const list = element("details");
  list.open = true;
  list.append(element("summary", "调整常做和偶尔做的菜"));
  const search = textInput();
  search.placeholder = "输入菜名";
  list.append(field("查找菜品", search));
  const rows = element("div", undefined, "tier-list");
  const choices = prefs.recipes.filter((r) => r.tier !== "想试").map((r) => {
    const choice = select({ 常做: "常做", 偶尔做: "偶尔做" }, r.tier);
    const row = field(r.name, choice);
    rows.append(row);
    return { r, row, choice };
  });
  search.addEventListener("input", () => {
    for (const { r, row } of choices) row.hidden = !r.name.includes(search.value.trim());
  });
  list.append(rows);
  const trials = prefs.recipes.filter((r) => r.tier === "想试").map((r) => r.name);
  const save = button("保存偏好", async () => {
    const updated = await api("/preferences", {
      version: prefs.version, shopping: mode.value === "shop",
      pantry: boxes.filter(([, box]) => box.checked).map(([name]) => name),
      tiers: Object.fromEntries(choices.filter(({ r, choice }) => r.tier !== choice.value)
        .map(({ r, choice }) => [r.number, choice.value])),
    });
    renderPreferences(updated);
    get("family").open = false;
    get("family").querySelector("summary").focus();
    notice("偏好已保存，下次生成或换菜时生效。");
  });
  editor.replaceChildren(field("补买食材", mode), element("h2", "家里常备的调料"), pantry, list);
  if (trials.length) editor.append(element("p", "想试的菜有" + trials.join("、") + "。", "muted"));
  const actions = element("div", undefined, "actions");
  actions.append(save, button("重新读取", loadPreferences, "secondary"));
  editor.append(actions);
}

async function loadPreferences() {
  renderPreferences(await api("/preferences"));
}

function renderFeedback(sheet) {
  const dish = menu.dishes.find((d) => d.recipe_id === menu.pending_trial);
  if (!dish) return;
  const panel = element("div", undefined, "panel menu-actions");
  panel.append(element("h2", dish.name + "，下次还做吗？"));
  const actions = element("div", undefined, "actions");
  for (const choice of ["常做", "偶尔做", "不喜欢", "跳过"]) {
    actions.append(button(choice, async () => {
      await api("/feedback", { day: menu.menu_date, recipe_id: dish.recipe_id, choice });
      delete menu.pending_trial;
      renderMenu();
      notice(choice === "跳过" ? "已跳过评价。" : "已保存评价。");
      await loadPreferences();
      if (choice === "不喜欢") await loadDishBlocklist();
    }, "secondary"));
  }
  panel.append(actions);
  sheet.append(panel);
}

async function tryDish() {
  const day = menu.menu_date;
  const body = revision();
  return menuOperation("正在搭配尝鲜菜…", "已换上尝鲜菜。", () => api("/menus/today/trial", body, day));
}

function renderMenu() {
  renderMenuStockNotice();
  const target = get("menu");
  const date = get("menu-date");
  date.textContent = new Intl.DateTimeFormat("zh-CN", {
    month: "long", day: "numeric", weekday: "short", timeZone: "Asia/Shanghai",
  }).format(new Date(menu.menu_date));
  date.dateTime = menu.menu_date;
  target.replaceChildren();
  if (menu.status === "insufficient") {
    const names = new Map(inventory.items.map((item) => [item.ingredient.id, item.ingredient.name]));
    const missing = menu.diagnostics?.missing?.length ? menu.diagnostics.missing : menu.diagnostics?.unavailable_ingredient_ids.map((id) => names.get(id)).filter(Boolean);
    const panel = element("div", undefined, "panel");
    panel.append(element("h2", "当前库存凑不齐三道菜"),
      element("p", missing?.length ? "请核对食材或调料：" + missing.join("、") : "请补录食材或检查家庭偏好。", "muted"));
    const hint = element("p", "愿意多买一两样？在「家庭偏好」选「允许补买」，保存后重新生成。", "muted");
    hint.id = "buy-hint";
    hint.hidden = shoppingEnabled;
    panel.append(hint);
    const link = element("a", "录入库存");
    link.href = "#stock";
    const actions = element("div", undefined, "actions");
    actions.append(link, button("试一道", tryDish, "secondary"), button("重新生成", generateMenu));
    panel.append(actions);
    target.append(panel);
    return;
  }

  const sheet = element("div", undefined, "menu-sheet app-frame");
  if (menu.supplemental_ingredients?.length) {
    const panel = element("div", undefined, "panel supplement-panel");
    panel.append(element("h2", "需补买"), element(
      "p", menu.supplemental_ingredients.map((item) => `${item.name} ${item.amount_hint}`).join("、"), "muted",
    ));
    sheet.append(panel);
  }

  const dishes = element("div", undefined, "dishes");
  for (const dish of menu.dishes) dishes.append(dishCard(dish));
  sheet.append(dishes);
  target.append(sheet);
  if (menu.status === "cooked") {
    sheet.append(element("p", "已确认今日做菜记录。", "panel menu-actions"));
    renderFeedback(sheet);
    return;
  }
  const actions = element("div", undefined, "actions menu-actions");
  const record = localButton("记录做过的菜", () => renderCooking(record));
  record.setAttribute("aria-controls", "cooking-editor");
  record.setAttribute("aria-expanded", "false");
  actions.append(button("换整套", () => replace("all"), "secondary"), button("试一道", tryDish, "secondary"), record);
  const cooking = element("div");
  cooking.id = "cooking-editor";
  sheet.append(actions, cooking);
}

function renderCooking(trigger) {
  const container = get("cooking-editor");
  const panel = element("div", undefined, "panel");
  panel.append(element("h2", "记录做过的菜"), element("p", "实际做了哪些菜？", "muted"));
  const checks = menu.dishes.map((dish) => {
    const check = checkbox();
    panel.append(field(dishLabel(dish) + " ", check));
    return [dish, check];
  });
  const remaining = element("div");
  const editors = new Map();
  const save = button("确认已做", async () => {
    const slots = checks.filter(([, check]) => check.checked).map(([dish]) => dish.slot);
    const updates = Array.from(editors, ([ingredient_id, entry]) => ({
      ingredient_id,
      outcome: entry.status.value,
      ...(entry.status.value === "low" ? { note: entry.note.value.trim() || null } : {}),
    }));
    const result = await api("/menus/today/confirm-cooked", {
      ...revision(), cooked_slots: slots, remaining: updates,
    }, menu.menu_date);
    menu = result.menu;
    renderMenu();
    notice("已保存做菜记录。");
    inventory = await api("/inventory");
    renderInventory();
    await loadHistory();
  });

  function update() {
    const tracked = new Map();
    const supplementIds = new Set((menu.supplemental_ingredients || []).map((item) => item.ingredient_id));
    for (const [dish, check] of checks) {
      if (!check.checked) continue;
      for (const item of dish.ingredients) {
        if (item.stock_policy === "tracked") tracked.set(item.ingredient_id, item.name);
      }
    }
    if (checks.some(([, check]) => check.checked)) {
      for (const item of menu.supplemental_ingredients || []) {
        tracked.set(item.ingredient_id, item.name);
      }
    }
    for (const id of editors.keys()) {
      if (!tracked.has(id)) editors.delete(id);
    }
    remaining.replaceChildren();
    if (tracked.size) remaining.append(element("h2", "确认食材剩余状态"));
    for (const [id, name] of tracked) {
      if (!editors.has(id)) {
        const row = element("fieldset");
        row.append(element("legend", name));
        const initial = supplementIds.has(id) ? "enough" : "unchanged";
        const status = select({ unchanged: "保留当前记录", enough: "充足", low: "还剩一些", empty: "用完了" }, initial);
        const note = textInput();
        const label = field("剩余备注", note);
        label.hidden = true;
        status.addEventListener("change", () => { label.hidden = status.value !== "low"; });
        row.append(field("剩余状态", status), label);
        editors.set(id, { row, status, note });
      }
      remaining.append(editors.get(id).row);
    }
    save.disabled = !checks.some(([, check]) => check.checked);
  }
  for (const [, check] of checks) check.addEventListener("change", update);
  update();
  const actions = element("div", undefined, "actions");
  actions.append(save, localButton("取消", () => {
    container.replaceChildren();
    trigger.setAttribute("aria-expanded", "false");
    trigger.focus();
  }, "secondary"));
  panel.append(remaining, actions);
  container.replaceChildren(panel);
  trigger.setAttribute("aria-expanded", "true");
  panel.scrollIntoView({ block: "start" });
  const firstCheck = checks[0]?.[1];
  if (firstCheck) firstCheck.focus();
  else panel.scrollIntoView({ block: "nearest" });
}

function historyDishPreferences(dishes) {
  const details = element("details", undefined, "history-dish-preferences");
  details.append(element("summary", "标记不爱吃的菜"));
  const list = element("ul", undefined, "dish-preference-list");
  for (const name of new Set(dishes.map((dish) => dish.name))) {
    const row = element("li");
    row.append(element("span", name), stopRecommendingButton(name));
    list.append(row);
  }
  details.append(list);
  return details;
}

async function loadHistory(append = false) {
  const history = await api("/cooking-history" + (append ? "?before=" + encodeURIComponent(historyCursor) : ""));
  const target = get("history-list");
  if (!append) target.replaceChildren();
  if (!append && !history.items.length) {
    const link = element("a", "查看今日菜单");
    link.href = "#today";
    target.append(element("p", "还没有做菜记录。", "muted"), link);
  }
  for (const entry of history.items) {
    const row = element("article", undefined, "card history-entry");
    const date = element("time", entry.cooking.menu_date);
    date.dateTime = entry.cooking.menu_date;
    const details = element("div", undefined, "history-details");
    details.append(element("h2", entry.dishes.map((dish) => dish.name).join("、")));
    const ingredients = entry.dishes.flatMap((dish) => dish.ingredients);
    if (ingredients.length) details.append(ingredientStrip(ingredients, 4));
    if (entry.dishes.length) details.append(historyDishPreferences(entry.dishes));
    row.append(date, details);
    target.append(row);
  }
  historyCursor = history.next_before;
  get("more-history").hidden = !historyCursor;
}

document.querySelector(".skip-link").addEventListener("click", (event) => {
  event.preventDefault();
  get("main-content").focus();
});

let taskPollTimer;
let taskPollInFlight = false;
let taskViewVersion = 0;
let activeTaskIds = new Set();
let taskMenuRefreshPending = false;
let taskProgressCollapsed = false;
let completedReplacementId;

function showTaskResult(message, jobId) {
  if (jobId) completedReplacementId = jobId;
  const result = get("task-progress-result");
  result.textContent = message;
  result.hidden = !message;
  taskProgressCollapsed = false;
  if (jobId) {
    for (const row of get("task-progress-list").children) {
      if (row.dataset.jobId === jobId) {
        row.remove();
        break;
      }
    }
  }
  updateTaskProgressVisibility();
}

function updateTaskProgressVisibility() {
  const hasContent = !get("menu-operation").hidden || get("task-progress-list").children.length > 0 ||
    !get("task-progress-result").hidden;
  get("task-progress").hidden = !hasContent || taskProgressCollapsed;
  const show = get("task-progress-show");
  show.hidden = !hasContent || !taskProgressCollapsed;
  if (show.hidden && document.activeElement === show) {
    get(hasContent ? "task-progress-hide" : "today-title").focus();
  }
}

function taskProgressVisible() {
  return !document.hidden && !get("today").hidden;
}

function renderTaskProgress(tasks) {
  const list = get("task-progress-list");
  const existing = new Map(Array.from(list.children, (row) => [row.dataset.jobId, row]));
  for (const { job_id, type, status } of tasks) {
    const row = existing.get(job_id);
    existing.delete(job_id);
    if (row?.dataset.status === status) continue;

    const name = type === "replacement" ? "换菜" : "定时生成菜单";
    const label = status === "queued" ? "排队中" : "执行中";
    const next = element("li", undefined, "task-progress-row");
    next.dataset.jobId = job_id;
    next.dataset.status = status;
    next.append(element("span", name), element("span", label, "task-progress-state"));
    if (row) row.replaceWith(next);
    else list.append(next);
  }
  for (const row of existing.values()) row.remove();
  updateTaskProgressVisibility();
}

async function pollTaskProgress() {
  if (!taskProgressVisible() || taskPollInFlight) return;
  taskPollInFlight = true;
  const version = taskViewVersion;
  const refresh = get("task-progress-refresh");
  const refreshError = get("task-progress-error");
  let receivedStatus = false;
  try {
    const { tasks } = await api("/menus/today/active-tasks");
    if (version !== taskViewVersion) return;
    receivedStatus = true;
    refreshError.hidden = true;
    const currentIds = new Set(tasks.map((task) => task.job_id));
    taskMenuRefreshPending ||= [...activeTaskIds].some((id) => !currentIds.has(id));
    activeTaskIds = currentIds;
    renderTaskProgress(tasks.filter(({ job_id }) => job_id !== completedReplacementId && job_id !== localJobId));
    if (!currentIds.has(completedReplacementId)) completedReplacementId = undefined;
    if (taskMenuRefreshPending && inventory && !busy) {
      const epoch = menuEpoch;
      const updatedMenu = await api("/menus/today");
      if (version !== taskViewVersion || epoch !== menuEpoch || busy) return;
      taskMenuRefreshPending = false;
      if (!menu || updatedMenu.menu_date > menu.menu_date ||
          (updatedMenu.menu_date === menu.menu_date && updatedMenu.revision > menu.revision)) {
        menu = updatedMenu;
        renderMenu();
      }
    }
  } catch {
    if (!receivedStatus && refresh.disabled && version === taskViewVersion) refreshError.hidden = false;
  } finally {
    taskPollInFlight = false;
    refresh.disabled = false;
    refresh.textContent = "刷新进度";
    if (taskProgressVisible()) {
      taskPollTimer = setTimeout(pollTaskProgress, version === taskViewVersion ? 2000 : 0);
    }
  }
}

function updateTaskPolling() {
  clearTimeout(taskPollTimer);
  taskViewVersion += 1;
  void pollTaskProgress();
}

function showView() {
  const destination = location.hash.slice(1);
  const views = ["today", "stock", "history"];
  const active = destination === "manual" ? "stock"
    : views.includes(destination) ? destination : "today";
  for (const id of views) get(id).hidden = id !== active;
  updateTaskPolling();
  for (const link of get("main-nav").querySelectorAll("a")) {
    if (link.hash === "#" + active) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  if (destination === "manual") {
    get("manual").open = true;
    get("manual").scrollIntoView({ block: "nearest" });
  } else {
    window.scrollTo(0, 0);
  }
}

showView();
window.addEventListener("hashchange", showView);
document.addEventListener("visibilitychange", updateTaskPolling);
get("task-progress-hide").addEventListener("click", () => {
  taskProgressCollapsed = true;
  updateTaskProgressVisibility();
  get("task-progress-show").focus();
});
get("task-progress-show").addEventListener("click", () => {
  taskProgressCollapsed = false;
  updateTaskProgressVisibility();
  get("task-progress-hide").focus();
});
get("task-progress-refresh").addEventListener("click", (event) => {
  if (!taskProgressVisible()) return;
  const refresh = event.currentTarget;
  refresh.disabled = true;
  refresh.textContent = "刷新中…";
  get("task-progress-error").hidden = true;
  clearTimeout(taskPollTimer);
  void pollTaskProgress();
});

get("image-progress-refresh").addEventListener("click", refreshImageProgress);
get("image-progress-hide").addEventListener("click", () => {
  imageProgressCollapsed = true;
  updateImageProgressVisibility();
  get("image-progress-show").focus();
});
get("image-progress-show").addEventListener("click", () => {
  imageProgressCollapsed = false;
  updateImageProgressVisibility();
  get("image-progress-hide").focus();
});

get("dish-blocklist").addEventListener("toggle", (event) => {
  if (event.currentTarget.open) void loadDishBlocklist();
});

get("stock-search").addEventListener("input", resetStockFilter);
get("stock-filter").addEventListener("change", (event) => {
  if (!event.target.matches('input[name="stock-state"]')) return;
  get("stock-filter-value").textContent = event.target.nextElementSibling.textContent;
  get("stock-filter").open = false;
  get("stock-filter").querySelector("summary").focus();
  resetStockFilter();
});
get("stock-filter").addEventListener("keydown", (event) => {
  if (event.key === "Escape") {
    get("stock-filter").open = false;
    get("stock-filter").querySelector("summary").focus();
  }
});
document.addEventListener("click", (event) => {
  const dropdown = get("stock-filter");
  if (!dropdown.contains(event.target)) dropdown.open = false;
});
get("stock-more").addEventListener("click", () => {
  stockLimit += stockPageSize;
  if (inventory) renderStockCards();
});

get("intake").addEventListener("submit", (event) => {
  event.preventDefault();
  run(async () => {
    const label = get("intake-label");
    const loading = get("intake-loading");
    const previewLoading = get("preview-loading");
    const preview = get("preview");
    label.hidden = true;
    loading.hidden = false;
    previewLoading.hidden = false;
    preview.replaceChildren();
    preview.hidden = true;
    preview.setAttribute("aria-busy", "true");
    const minimumLoading = new Promise((resolve) => setTimeout(resolve, 350));
    try {
      renderPreview(await api("/inventory/parse", { text: get("stock-text").value }));
    } finally {
      await minimumLoading;
      label.hidden = false;
      loading.hidden = true;
      previewLoading.hidden = true;
      preview.hidden = false;
      preview.removeAttribute("aria-busy");
      if (preview.firstChild && !get("stock").hidden) {
        preview.tabIndex = -1;
        preview.focus();
        preview.scrollIntoView({ block: "start" });
      }
    }
  }, get("intake-submit"));
});
get("manual-form").addEventListener("submit", (event) => event.preventDefault());
get("more-history").addEventListener("click", (event) => run(() => loadHistory(true), event.currentTarget));

get("menu-retry").addEventListener("click", (event) => {
  if (retryMenu) void run(retryMenu, event.currentTarget);
});

async function initialize() {
  get("menu-retry").hidden = true;
  try {
    const images = await api("/ingredient-images").catch(() => ({ ids: [] }));
    for (const id of images.ids) generatedImageIds.add(id);
    inventory = await api("/inventory");
    renderInventory();
    await loadHistory();
    await loadPreferences().catch(() => {
      get("family-editor").replaceChildren(button("重新读取偏好", loadPreferences));
    });
    showTaskResult("");
    await refreshMenu();
  } catch (error) {
    get("menu").textContent = "暂时无法读取今日菜单。";
    showMenuFailure(error, initialize);
  }
}

run(initialize);
