(function () {
  "use strict";
  const path = "./host_runtime/native_formatter";
  let current = window.DocxToolNativeFormatter;
  let pending;

  function loadScript(version, signal) {
    return new Promise((resolve, reject) => {
      const script = document.createElement("script");
      let candidate;
      script.docxToolRegisterFormatter = (value) => { candidate = value; };
      const finish = (error) => {
        signal.removeEventListener("abort", abort);
        script.remove();
        if (error) reject(error);
        else resolve(candidate);
      };
      const abort = () => finish("WPS_NATIVE_REFRESH_UPDATE_TIMEOUT");
      script.src = path + ".js?formatter_version=" + version;
      script.onload = () => finish();
      script.onerror = () => finish("WPS_NATIVE_REFRESH_UPDATE_LOAD_FAILED");
      signal.addEventListener("abort", abort, { once: true });
      document.head.appendChild(script);
    });
  }

  async function check() {
    if (typeof AbortController !== "function") {
      return { formatter: current, status: "retained", errorCode: "WPS_NATIVE_REFRESH_UPDATE_UNSUPPORTED" };
    }
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 1500);
    let errorCode = "WPS_NATIVE_REFRESH_VERSION_UNAVAILABLE";
    try {
      const response = await fetch(path + "_version.json", {
        cache: "no-store", credentials: "same-origin", redirect: "error", signal: controller.signal
      });
      if (!response.ok) throw new Error(errorCode);
      const { version } = await response.json();
      errorCode = "WPS_NATIVE_REFRESH_VERSION_INVALID";
      if (typeof version !== "string" || !/^[1-9][0-9]{0,8}$/.test(version)) throw new Error(errorCode);
      if (current.version === version) return { formatter: current, status: "unchanged" };
      const candidate = await loadScript(version, controller.signal);
      errorCode = "WPS_NATIVE_REFRESH_VERSION_MISMATCH";
      if (candidate?.version !== version || candidate.apiVersion !== 1 || candidate.supportsAsyncBatches !== true ||
          candidate.supportsStagedBatches !== true || candidate.supportsParagraphYield !== true ||
          candidate.supportsDocumentBatch !== true ||
          typeof candidate.apply !== "function" || typeof candidate.normalizeTrialSnapshot !== "function") {
        throw new Error(errorCode);
      }
      current = candidate;
      return { formatter: current, status: "updated" };
    } catch (error) {
      if (controller.signal.aborted) errorCode = "WPS_NATIVE_REFRESH_UPDATE_TIMEOUT";
      else if (typeof error === "string") errorCode = error;
      return { formatter: current, status: "retained", errorCode };
    } finally {
      clearTimeout(timer);
    }
  }

  window.DocxToolResolveNativeFormatter = function () {
    if (!pending) pending = check().finally(() => { pending = undefined; });
    return pending;
  };
})();
