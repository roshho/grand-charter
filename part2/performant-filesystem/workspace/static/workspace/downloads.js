function csrfToken() {
  return document.querySelector('input[name="csrfmiddlewaretoken"]')?.value
    ?? document.cookie.match(/(?:^|; )csrftoken=([^;]+)/)?.[1] ?? "";
}

function postSelection(url, ids) {
  return fetch(url, {
    method: "POST",
    headers: {"Content-Type": "application/json", "X-CSRFToken": csrfToken()},
    body: JSON.stringify(ids),
  });
}

async function fetchPlan(control, ids) {
  const response = await postSelection(control.dataset.planUrl, ids);
  if (!response.ok) throw new Error("No readable files to download.");
  return response.json();
}

async function prepareArchive(url, ids) {
  let response = await postSelection(url, ids);
  const deadline = Date.now() + 30 * 60_000;
  while (true) {
    const job = await response.json().catch(() => ({}));
    if (!response.ok || job.state === "failed") throw new Error(job.error || "Archive unavailable.");
    if (job.state === "ready") return job.file_url;
    if (Date.now() >= deadline) throw new Error("The archive is still building. Retry to check its status.");
    await new Promise(resolve => setTimeout(resolve, 2000));
    response = await fetch(job.status_url);
  }
}

function browserDownload(plan, ids) {
  if (plan.kind !== "zip") {
    for (const file of plan.files) {
      const anchor = document.createElement("a");
      anchor.href = file.url;
      anchor.download = file.name;
      anchor.click();
    }
    return;
  }
  const form = document.createElement("form");
  form.method = "POST";
  form.action = plan.url;
  for (const [name, value] of [
    ["csrfmiddlewaretoken", csrfToken()], ["selection", JSON.stringify(ids)],
  ]) {
    const field = document.createElement("input");
    field.type = "hidden";
    field.name = name;
    field.value = value;
    form.append(field);
  }
  document.body.append(form);
  form.submit();
  form.remove();
}

async function availableDestination(directory, name) {
  const dot = name.lastIndexOf(".");
  const extension = dot > 0 ? name.slice(dot) : "";
  const stem = extension ? name.slice(0, dot) : name;
  for (let number = 0; ; number += 1) {
    const candidate = number ? stem + " (" + number + ")" + extension : name;
    try {
      await directory.getFileHandle(candidate);
    } catch (error) {
      if (error.name === "NotFoundError") {
        return directory.getFileHandle(candidate, {create: true});
      }
      if (error.name !== "TypeMismatchError") throw error;
    }
  }
}

async function saveResponse(handle, response, {archive = false, size = null} = {}) {
  if (!response.ok || !response.body) {
    if (response.status === 409) throw new Error("Selection changed. Retry the download.");
    throw new Error("The file is unavailable.");
  }
  const sink = await handle.createWritable();
  const length = response.headers.get("Content-Length");
  const expectedBytes = length === null || response.headers.get("Content-Encoding")
    ? size : Number(length);
  let total = 0;
  let tail = new Uint8Array(0);
  try {
    await response.body.pipeThrough(new TransformStream({
      transform(chunk, controller) {
        total += chunk.length;
        if (archive) {
          const suffix = chunk.subarray(Math.max(0, chunk.length - 22));
          const combined = new Uint8Array(tail.length + suffix.length);
          combined.set(tail);
          combined.set(suffix, tail.length);
          tail = combined.slice(-22);
        }
        controller.enqueue(chunk);
      },
    })).pipeTo(sink, {preventClose: true, preventAbort: true});
    if (expectedBytes !== null && total !== expectedBytes) {
      throw new Error("The download ended before all bytes arrived.");
    }
    // The generated ZIP has no comment. Its final directory record confirms a complete stream.
    if (archive && (tail.length !== 22
      || new DataView(tail.buffer).getUint32(0, true) !== 0x06054b50
      || tail[20] !== 0 || tail[21] !== 0)) {
      throw new Error("The archive ended before all bytes arrived.");
    }
    await sink.close();
  } catch (error) {
    await sink.abort().catch(() => {});
    throw error;
  }
}

function bindDownloader(control) {
  const button = control.querySelector("[data-download-selected]");
  const status = control.querySelector("[data-download-status]");
  const selectAll = control.querySelector("[data-select-all]");
  const summary = control.querySelector("[data-selection-summary]");
  const clear = control.querySelector("[data-clear-selection]");
  const initialLabel = button.textContent;
  const completed = new Set();
  let selection = {ids: [], plan: null};
  let busy = false;

  function updateButton() {
    button.disabled = busy || !selection.plan;
    if (clear) clear.disabled = busy;
  }

  async function updateSelection() {
    const inputs = [...control.querySelectorAll('input[name="download-item"]')];
    const ids = inputs.filter(input => input.checked).map(input => input.value);
    if (selectAll) {
      selectAll.disabled = inputs.length === 0;
      selectAll.checked = inputs.length > 0 && ids.length === inputs.length;
      selectAll.indeterminate = ids.length > 0 && !selectAll.checked;
    }
    if (summary) {
      summary.textContent = ids.length ? `${ids.length} selected` : `${inputs.length} ${inputs.length === 1 ? "item" : "items"} on this page`;
    }
    if (clear) clear.hidden = ids.length === 0;
    const pending = {ids, plan: null};
    selection = pending;
    completed.clear();
    button.textContent = initialLabel;
    status.textContent = "";
    updateButton();
    if (!ids.length) return;
    try {
      const plan = await fetchPlan(control, ids);
      if (selection === pending) selection.plan = plan;
    } catch (error) {
      if (selection === pending) status.textContent = error.message;
    } finally {
      updateButton();
    }
  }

  control.addEventListener("change", event => {
    if (selectAll && event.target === selectAll) {
      for (const input of control.querySelectorAll('input[name="download-item"]')) input.checked = selectAll.checked;
      updateSelection();
    } else if (event.target.matches('input[name="download-item"]')) updateSelection();
  });
  clear?.addEventListener("click", () => {
    for (const input of control.querySelectorAll('input[name="download-item"]')) input.checked = false;
    selectAll?.focus();
    updateSelection();
  });
  control.addEventListener("workspace-items-changed", updateSelection);
  button.addEventListener("click", async () => {
    const current = selection;
    const plan = current.plan;
    if (busy || !plan) return;
    busy = true;
    updateButton();
    try {
      const directory = plan.kind === "individual";
      const picker = directory ? window.showDirectoryPicker : window.showSaveFilePicker;
      let destination;
      if (typeof picker === "function") {
        try {
          destination = await picker.call(window, directory
            ? {mode: "readwrite"} : {suggestedName: plan.name});
        } catch (error) {
          if (error.name !== "AbortError") throw error;
          status.textContent = "Cancelled";
          return;
        }
      }

      const latest = await fetchPlan(control, current.ids);
      current.plan = latest;
      if (latest.kind !== plan.kind) throw new Error("Selection changed. Retry the download.");
      if (latest.background_url) {
        status.textContent = "Preparing archive…";
        const file = await prepareArchive(latest.background_url, current.ids);
        if (destination) {
          status.textContent = "Downloading archive…";
          await saveResponse(destination, await fetch(file), {archive: true});
        } else {
          const anchor = document.createElement("a");
          anchor.href = file;
          anchor.download = latest.name;
          anchor.click();
        }
        status.textContent = destination ? "Complete" : "Sent to browser";
        return;
      }
      if (!destination) {
        browserDownload(latest, current.ids);
        status.textContent = "Sent to browser";
        return;
      }
      if (latest.kind === "zip") {
        status.textContent = "Downloading archive…";
        await saveResponse(destination, await postSelection(latest.url, current.ids), {archive: true});
      } else {
        for (const file of latest.files) {
          if (completed.has(file.id)) continue;
          status.textContent = "Downloading " + file.name + "…";
          const handle = directory ? await availableDestination(destination, file.name) : destination;
          await saveResponse(handle, await fetch(file.url), {size: file.size});
          completed.add(file.id);
        }
      }
      completed.clear();
      button.textContent = initialLabel;
      status.textContent = "Complete";
    } catch (error) {
      button.textContent = "Retry";
      status.textContent = "Failed. " + error.message;
    } finally {
      busy = false;
      updateButton();
    }
  });
  updateSelection();
}

for (const control of document.querySelectorAll("[data-download-picker]")) bindDownloader(control);
