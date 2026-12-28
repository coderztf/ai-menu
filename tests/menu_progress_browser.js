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
    find("保存偏好").click();
    await wait(() => !q("#family").open);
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
    await real("/report", {method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({checks})});
  } catch (error) {
    await real("/report", {method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({checks,error:String(error)})});
  }
})();
