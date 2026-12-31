document.addEventListener("DOMContentLoaded", () => {
  const pairStatus = document.getElementById("pairStatus");
  const childLabel = document.getElementById("childLabel");
  const apiBaseInput = document.getElementById("apiBaseUrl");
  const appBaseInput = document.getElementById("appBaseUrl");
  const childLabelInput = document.getElementById("childLabelInput");
  const tokenInput = document.getElementById("deviceToken");
  const saveBtn = document.getElementById("saveBtn");
  const openParentBtn = document.getElementById("openParentBtn");
  const feedback = document.getElementById("feedback");

  function refresh() {
    chrome.runtime.sendMessage({ type: "GET_CONFIG" }, (res) => {
      if (!res) return;
      pairStatus.textContent = res.paired ? "Paired & Active" : "Not Paired";
      pairStatus.style.color = res.paired ? "#059669" : "#DC2626";
      childLabel.textContent = res.childLabel || "Unpaired Device";
      apiBaseInput.value = res.apiBaseUrl || "";
      appBaseInput.value = res.appBaseUrl || "";
      childLabelInput.value = res.childLabel || "";
    });
  }

  saveBtn.addEventListener("click", () => {
    feedback.textContent = "";
    chrome.runtime.sendMessage({
      type: "SAVE_CONFIG",
      apiBaseUrl: apiBaseInput.value,
      appBaseUrl: appBaseInput.value,
      childLabel: childLabelInput.value,
      deviceToken: tokenInput.value
    }, (res) => {
      tokenInput.value = "";
      feedback.style.color = res?.paired ? "#059669" : "#D97706";
      feedback.textContent = res?.paired
        ? "Saved! Device is paired."
        : "Saved locally (add pairing token to enable API checks).";
      refresh();
    });
  });

  openParentBtn.addEventListener("click", () => {
    const base = (appBaseInput.value || "").trim().replace(/\/$/, "");
    if (!base) {
      feedback.style.color = "#DC2626";
      feedback.textContent = "Enter your App Base URL first.";
      return;
    }
    chrome.tabs.create({ url: `${base}/#parent` });
  });

  refresh();
});
