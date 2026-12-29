// Test-only network controls. All mutations still hit the temporary server.
(async () => {
  const real = window.fetch.bind(window);
  const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
  const q = s => document.querySelector(s);
  const find = text => [...document.querySelectorAll("button")].find(b => b.textContent === text);
  const wait = async test => {
    for (let n = 0; n < 240; n++) {
      if (test()) return;
      await sleep(20);
    }
    throw Error(String(test));
  };
  const checks = [];
  function check(ok, label) {
    if (!ok) throw Error(label);
    checks.push(label);
  }
  const keys = [];
  let release, poll = [], hold = false, stale, releasePoll;
  window.fetch = async (path, options) => {
    if (path.endsWith("/inventory/parse")) {
      // Simulate partial recognition without sending any data to a model.
      const stock = await (await real("./api/v1/inventory")).json();
      const tomato = stock.items.find(item => item.ingredient.name === "番茄");
      return Response.json({
        stock_version: stock.stock_version,
        items: [{ ingredient_id: tomato.ingredient.id, state: "low", note: "剩一个" }],
        unresolved: [{ text: "一袋", reason: "缺少名称" }],
      });
    }
    if (path.endsWith("/active-tasks")) return Response.json({ tasks: poll });
    if (path.endsWith("/menus/today") && hold) {
      hold = false;
      await new Promise(resolve => { releasePoll = resolve; });
      return Response.json(stale);
    }
    if (path.endsWith("/generate")) {
      keys.push(options.headers["Idempotency-Key"]);
      if (keys.length === 2) await new Promise(resolve => { release = resolve; });
      const response = await real(path, options);
      if (keys.length === 3) throw TypeError("dropped response after commit");
      return response;
    }
    return real(path, options);
  };
  const refresh = async () => {
    await wait(() => !q("#task-progress-refresh").disabled);
    q("#task-progress-refresh").click();
  };
  try {
    await wait(() => find("重新生成") && q("#menu-operation").hidden);
    check(q("#task-progress-result").textContent.includes("生菜") && !q("#buy-hint").hidden, "首次无解和补买提示");
    find("重新生成").click();
    find("重新生成").click();
    await wait(() => release);
    await refresh();
    await sleep(80);
    check(keys.length === 2 && !q("#task-progress").hidden && !q("#menu-operation").hidden, "连点和空轮询");
    q("#task-progress-hide").click();
    check(!q("#task-progress-show").hidden, "收起");
    q("#task-progress-show").click();
    release();
    await wait(() => q("#menu-operation").hidden);
    check(q("#task-progress-result").textContent.includes("凑不齐"), "再次无解");
    stale = await (await real("./api/v1/menus/today")).json();
    q("#family").open = true;
    q("#family-editor select").value = "shop";
    check(document.querySelectorAll(".pantry-options input").length === 11, "展示十一种常备调料");
    find("保存偏好").click();
    await wait(() => !q("#family").open);
    check((await (await real("./api/v1/preferences")).json()).shopping, "回读补买模式");
    find("重新生成").click();
    await wait(() => !q("#menu-retry").hidden);
    check(q("#task-progress-result").textContent.includes("连接失败"), "断线");
    poll = [{ job_id: "other", type: "scheduled", status: "running" }];
    await refresh();
    await wait(() => q("#task-progress-list li"));
    poll = [];
    hold = true;
    await refresh();
    await wait(() => releasePoll);
    q("#menu-retry").click();
    await wait(() => q(".supplement-panel"));
    releasePoll();
    await sleep(120);
    const saved = await (await real("./api/v1/menus/today")).json();
    check(keys[2] === keys[3] && saved.revision === stale.revision + 1, "原键重放只写一次");
    check(q(".supplement-panel") && q("#task-progress-result").textContent.includes("已生成"), "旧轮询未覆盖");
    find("试一道").click();
    await wait(() => q("#task-progress-result").textContent.includes("没有其他"));
    check(q(".dish-card"), "无尝鲜保留原菜单");
    find("换整套").click();
    check(!q("#menu-operation").hidden, "整换进度");
    await wait(() => q("#task-progress-result").textContent.includes("已更换整套"));
    check(q(".supplement-panel").textContent.includes("油麦菜"), "整换更新清单");
    check(document.documentElement.scrollWidth <= innerWidth, "无横向溢出");
    const all = selector => [...document.querySelectorAll(selector)];
    const nav = async view => {
      q(`#main-nav a[href="#${view}"]`).click();
      await wait(() => !q("#" + view).hidden);
      check(q("#main-nav [aria-current]").hash === "#" + view, view + " 当前导航");
    };
    const greens = all(".dish-card").find(row => row.querySelector("h2").textContent.includes("油麦菜"));
    greens.querySelector(".dish-actions button + button").click();
    await wait(() => q("#task-progress-result").textContent.includes("已换一道菜"));
    check(q(".supplement-panel").textContent.includes("生菜") &&
      ["青椒肉丝", "番茄炒蛋"].every(name => q(".dishes").textContent.includes(name)), "单换保留两菜并更新补买");
    const expand = q(".dish-card [aria-controls]");
    expand.click();
    check(expand.getAttribute("aria-expanded") === "true" && q(".recipe ol li"), "展开食材做法");
    expand.click();
    check(q(".recipe").hidden, "收起食材做法");
    await nav("history");
    check(q("#history-list a").hash === "#today", "空历史返回菜单");
    await nav("stock");
    const search = q("#stock-search");
    search.value = "番茄";
    search.dispatchEvent(new Event("input"));
    q('input[value="empty"]').click();
    check(!q("#stock-empty").hidden, "状态和搜索组合无结果");
    q('input[value="enough"]').click();
    check(all(".stock-card").length === 1, "状态和搜索组合命中");
    q(".stock-card .text-action").click();
    check(q("#manual").open && q("#manual select").selectedOptions[0].textContent === "番茄", "行内调整选中食材");
    q("#manual").open = false;
    q("#stock-text").value = "番茄剩一个，还有一袋";
    q("#intake-submit").click();
    await wait(() => q("#preview fieldset") && !q("#preview").hidden);
    check(find("确认录入").disabled, "部分识别等待明确确认");
    q("#preview .panel > label input").click();
    check(!find("确认录入").disabled, "允许只保存已识别项");
    find("返回修改").click();
    check(!q("#preview fieldset") && q("#stock-text").value.includes("番茄"), "返回保留原输入");
    await nav("today");
    await sleep(20);
    find("记录做过的菜").click();
    check(find("确认已做").disabled, "未选禁提交");
    const first = q("#cooking-editor input");
    const cookedName = first.parentNode.textContent.trim();
    first.click();
    const fields = all("#cooking-editor fieldset");
    check(fields.some(row => row.querySelector("legend").textContent === "生菜" &&
      row.querySelector("select").value === "enough"), "补买默认充足");
    check(fields.every(row => row.querySelector("legend").textContent === "生菜" ||
      row.querySelector("select").value === "unchanged"), "其他食材默认保留");
    await sleep(20);
    find("取消").click();
    check(!q("#cooking-editor input") && document.activeElement === find("记录做过的菜"), "取消并恢复焦点");
    await sleep(20);
    find("记录做过的菜").click();
    q("#cooking-editor input").click();
    await sleep(20);
    find("确认已做").click();
    await wait(() => q(".history-entry"));
    check(!find("换整套") && !find("换这道"), "已做锁定");
    await nav("history");
    check(q(".history-entry h2").textContent === cookedName, "历史仅显示已勾选菜");
    q(".history-dish-preferences summary").click();
    q(".dish-preference-list button").click();
    await wait(() => q("#dish-blocklist-names li"));
    q("#dish-blocklist summary").click();
    await wait(() => !q("#dish-blocklist-status").textContent);
    q("#dish-blocklist-names button").click();
    await wait(() => !q("#dish-blocklist-names li"));
    check(q("#dish-blocklist-status").textContent.includes("还没有"), "历史屏蔽与解除");
    const readItems = async () => (await (await real("./api/v1/inventory")).json()).items;
    check((await readItems()).some(x => x.ingredient.name === "生菜" && x.state === "enough"), "回读补买食材");
    await nav("stock");
    const originalConfirm = window.confirm;
    try {
      window.confirm = () => true;
      q(".stock-card .delete-action").click();
      await wait(() => q("#notice").textContent.includes("食材已删除"));
      check(!(await readItems()).some(x => x.ingredient.name === "番茄"), "回读已删除食材");
    } finally {
      window.confirm = originalConfirm;
    }
    q("#open-manual").click();
    const picker = q("#manual select");
    picker.value = "new";
    picker.dispatchEvent(new Event("change"));
    q("#manual input").value = "番茄";
    find("保存库存").click();
    await wait(() => q("#notice").textContent.includes("库存已更新"));
    check((await readItems()).some(x => x.ingredient.name === "番茄" && x.state === "enough"), "再次录入恢复食材");
    await nav("history");
    await real("/report", {method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({checks})});
  } catch (error) {
    await real("/report", {method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({checks,error:String(error)})});
  }
})();
