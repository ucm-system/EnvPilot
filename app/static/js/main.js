/* EnvPilot 公共 JS：确认弹窗、提示条自动消失等 */
(function () {
  "use strict";

  // 删除二次确认 / 任务执行确认：所有带 data-confirm 属性的 form 或 a
  document.addEventListener("submit", function (e) {
    var t = e.target.closest("[data-confirm]");
    if (t && !window.confirm(t.getAttribute("data-confirm"))) {
      e.preventDefault();
    }
  });
  document.addEventListener("click", function (e) {
    var link = e.target.closest("a[data-confirm]");
    if (link && !window.confirm(link.getAttribute("data-confirm"))) {
      e.preventDefault();
      e.stopPropagation();
    }
  });

  // 提示条自动消失
  setTimeout(function () {
    document.querySelectorAll(".alert-flash").forEach(function (el) {
      el.classList.add("fade");
      setTimeout(function () { el.remove(); }, 400);
    });
  }, 4000);

  // 提交按钮：防重复点击 + “处理中”加载反馈。
  // 巡检 / 连接测试 / 一键巡检等同步操作耗时数秒，立即给出视觉反馈，避免页面像卡死。
  document.addEventListener("submit", function (e) {
    var btn = e.target.querySelector("button[type=submit]");
    if (btn && !btn.disabled) {
      btn.dataset.origHtml = btn.innerHTML;
      btn.disabled = true;
      btn.innerHTML = '<span class="spinner-border spinner-border-sm me-1"></span>处理中...';
      // 兜底恢复（正常情况下页面会跳转）
      setTimeout(function () {
        btn.disabled = false;
        if (btn.dataset.origHtml) { btn.innerHTML = btn.dataset.origHtml; }
      }, 20000);
    }
  });
})();
