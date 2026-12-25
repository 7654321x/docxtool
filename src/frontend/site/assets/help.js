/* Copy the help contact email. */
(function () {
  const email = document.getElementById("contactEmail");
  const button = document.getElementById("copyContactEmail");
  const status = document.getElementById("contactCopyStatus");
  if (!email || !button || !status) return;

  button.addEventListener("click", async () => {
    status.textContent = "";
    if (!navigator.clipboard || !navigator.clipboard.writeText) {
      status.textContent = "请选中邮箱文字，手动复制";
      return;
    }
    button.disabled = true;
    try {
      await navigator.clipboard.writeText(email.textContent.trim());
      status.textContent = "已复制邮箱";
    } catch {
      status.textContent = "复制未成功，请选中邮箱文字，手动复制";
    } finally {
      button.disabled = false;
    }
  });
})();
