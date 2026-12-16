(() => {
  const panel = document.querySelector("[data-upload-destination]");
  if (!panel) return;

  const folder = panel.dataset.uploadDestination;
  const token = panel.querySelector("[name=csrfmiddlewaretoken]").value;
  const list = panel.querySelector("[data-upload-list]");
  const notice = panel.querySelector("[data-upload-notice]");
  const refresh = panel.querySelector("[data-upload-refresh]");
  const dialog = panel.querySelector("[data-upload-conflict]");
  const pending = [];
  let running = 0;
  let preparing = 0;
  let changed = false;
  let nextDialog = Promise.resolve();

  async function sha256(bytes) {
    return new Uint8Array(await crypto.subtle.digest("SHA-256", bytes));
  }

  async function resumeKey(records) {
    const manifest = records.map(entry => [entry.path, entry.kind, entry.size, entry.file?.lastModified])
      .sort((a, b) => a[0].localeCompare(b[0]));
    const digest = await sha256(new TextEncoder().encode(JSON.stringify([panel.dataset.uploadMember, folder, manifest])));
    return "workspace:upload:" + btoa(String.fromCharCode(...digest));
  }

  function resumeEntry(key) {
    try {
      return JSON.parse(sessionStorage.getItem(key));
    } catch {
      return null;
    }
  }

  function remember(batch, remove = false) {
    try {
      if (remove) sessionStorage.removeItem(batch.resumeKey);
      else sessionStorage.setItem(batch.resumeKey, JSON.stringify({key: batch.key, choices: [...batch.choices]}));
    } catch {
      // Retrying in the current tab still uses the same server upload IDs.
    }
  }

  function updateRefresh() {
    refresh.hidden = !changed;
    refresh.disabled = preparing > 0 || running > 0 || pending.length > 0;
  }

  refresh.addEventListener("click", () => location.reload());

  function conflictChoice(path) {
    const result = nextDialog.then(() => new Promise((resolve) => {
      dialog.querySelector("[data-upload-conflict-path]").textContent = path;
      dialog.returnValue = "cancel";
      dialog.addEventListener("close", () => resolve(dialog.returnValue), {once: true});
      dialog.showModal();
    }));
    nextDialog = result.catch(() => undefined);
    return result;
  }

  function queueRow(path, retryText) {
    const row = document.createElement("li");
    row.className = "toolbar";
    row.innerHTML = '<span data-upload-name></span><span data-upload-state role="status"></span>'
      + '<progress max="100" value="0" hidden></progress><button type="button" hidden></button>';
    row.querySelector("[data-upload-name]").textContent = path;
    const retry = row.querySelector("button");
    retry.textContent = retryText;
    list.append(row);
    return {state: row.querySelector("[data-upload-state]"), progress: row.querySelector("progress"), retry};
  }

  async function begin(records) {
    if (!records.length) return;
    const count = records.filter((entry) => entry.kind === "file").length;
    const resume = await resumeKey(records);
    const previous = resumeEntry(resume);
    const batch = {
      key: previous?.key ?? crypto.randomUUID(),
      resumeKey: resume,
      entries: records.map(({path, kind, size}) => ({path, kind, size})),
      files: new Map(records.filter((entry) => entry.file).map(({path, file}) => [path, file])),
      choices: new Map(previous?.choices),
      ui: queueRow(count ? `${count} selected file${count === 1 ? "" : "s"}` : "Selected folders", "Retry selection"),
    };
    batch.ui.retry.addEventListener("click", () => prepare(batch));
    await prepare(batch);
  }

  async function prepare(batch) {
    preparing += 1;
    batch.ui.retry.hidden = true;
    batch.ui.state.textContent = "Preparing…";
    updateRefresh();
    try {
      while (true) {
        const response = await fetch("/api/uploads/", {
          method: "POST",
          headers: {"Content-Type": "application/json", "X-CSRFToken": token},
          body: JSON.stringify({
            folder, batch_key: batch.key, entries: batch.entries, choices: Object.fromEntries(batch.choices),
          }),
        });
        const data = await response.json();
        if (response.status === 409 && data.conflicts?.length) {
          for (const path of data.conflicts) {
            const choice = await conflictChoice(path);
            if (choice === "cancel") {
              batch.ui.state.textContent = "Cancelled.";
              return;
            }
            batch.choices.set(path, choice);
          }
          continue;
        }
        if (!response.ok) throw new Error(data.error || "Could not prepare the upload.");
        batch.resumable = data.uploads.some(upload => upload.multipart);
        batch.remaining = new Set(data.uploads.map(upload => upload.id));
        if (batch.resumable) remember(batch);
        for (const path of data.skipped) queueRow(path, "Retry").state.textContent = "Skipped.";
        for (const upload of data.uploads) {
          const file = batch.files.get(upload.path);
          if (!file) continue;
          const transfer = {...upload, batch, file, ui: queueRow(upload.path, "Retry")};
          transfer.ui.progress.setAttribute("aria-label", `Upload progress for ${upload.path}`);
          transfer.ui.retry.addEventListener("click", () => enqueue(transfer));
          enqueue(transfer);
        }
        batch.ui.state.textContent = data.uploads.length ? "Transfers queued." : "Selection processed.";
        changed = true;
        return;
      }
    } catch (error) {
      batch.ui.state.textContent = error.message || "Could not prepare the upload.";
      batch.ui.retry.hidden = false;
    } finally {
      preparing -= 1;
      updateRefresh();
    }
  }

  function enqueue(transfer) {
    transfer.ui.retry.hidden = true;
    transfer.ui.state.textContent = "Queued.";
    transfer.ui.progress.value = 0;
    transfer.ui.progress.hidden = true;
    pending.push(transfer);
    drain();
  }

  function drain() {
    while (running < 3 && pending.length) {
      running += 1;
      upload(pending.shift()).finally(() => {
        running -= 1;
        drain();
      });
    }
    updateRefresh();
  }

  function send(transfer) {
    return new Promise((resolve, reject) => {
      const request = new XMLHttpRequest();
      const options = transfer.choice ? `?choice=${transfer.choice}` : "";
      request.open("PUT", `/api/uploads/${transfer.id}/${options}`);
      request.setRequestHeader("X-CSRFToken", token);
      request.setRequestHeader("Content-Type", "application/octet-stream");
      request.responseType = "json";
      request.upload.addEventListener("progress", (event) => {
        if (event.lengthComputable && event.total) transfer.ui.progress.value = 100 * event.loaded / event.total;
      });
      request.addEventListener("load", () => resolve({status: request.status, data: request.response}));
      const interrupted = () => reject(new Error("The transfer was interrupted."));
      request.addEventListener("error", interrupted);
      request.addEventListener("abort", interrupted);
      request.addEventListener("timeout", interrupted);
      request.send(transfer.choice === "skip" ? null : transfer.file);
    });
  }

  async function multipartRequest(transfer, body) {
    const response = await fetch(`/api/uploads/${transfer.id}/multipart/`, {
      method: "POST",
      headers: {"Content-Type": "application/json", "X-CSRFToken": token},
      body: JSON.stringify(body),
    });
    return {status: response.status, data: await response.json()};
  }

  function sendPart(url, part, checksum, progress) {
    return new Promise((resolve, reject) => {
      const request = new XMLHttpRequest();
      request.open("PUT", url);
      request.setRequestHeader("x-amz-checksum-sha256", checksum);
      request.upload.addEventListener("progress", event => progress(event.loaded));
      request.addEventListener("load", () => {
        if (request.status >= 200 && request.status < 300) resolve(request.getResponseHeader("ETag"));
        else reject(new Error("Storage rejected a part. Retry to resume."));
      });
      const interrupted = () => reject(new Error("A part was interrupted. Retry to resume."));
      request.addEventListener("error", interrupted);
      request.addEventListener("abort", interrupted);
      request.addEventListener("timeout", interrupted);
      request.send(part);
    });
  }

  function partReceipt(transfer, number, receipt) {
    const key = `workspace:part:${transfer.id}:${number}`;
    try {
      if (receipt === null) sessionStorage.removeItem(key);
      else if (receipt) sessionStorage.setItem(key, JSON.stringify(receipt));
      else return JSON.parse(sessionStorage.getItem(key));
    } catch {
      return null;
    }
  }

  async function sendMultipart(transfer) {
    const finish = () => multipartRequest(transfer, {action: "finish", choice: transfer.choice});
    if (transfer.choice === "skip") return finish();
    const begin = await multipartRequest(transfer, {action: "begin"});
    if (begin.status !== 200) return begin;
    if (begin.data.result) return {status: 201, data: begin.data.result};
    if (begin.data.ready) return finish();

    const file = transfer.file;
    const progress = offset => { transfer.ui.progress.value = 100 * offset / file.size; };
    const {partBytes, completed} = begin.data;
    transfer.partCount = Math.ceil(file.size / partBytes);
    for (let offset = 0, number = 1; offset < file.size; offset += partBytes, number += 1) {
      const part = file.slice(offset, offset + partBytes);
      const checksum = btoa(String.fromCharCode(...await sha256(await part.arrayBuffer())));
      const uploaded = completed[number];
      const receipt = partReceipt(transfer, number);
      if (uploaded?.checksum !== checksum && !(uploaded && receipt?.checksum === checksum && receipt.etag === uploaded.etag)) {
        const signed = await multipartRequest(transfer, {action: "part", number, checksum});
        if (signed.status !== 200) return signed;
        const etag = await sendPart(signed.data.url, part, checksum, loaded => progress(offset + loaded));
        if (etag) partReceipt(transfer, number, {etag, checksum});
      }
      progress(offset + part.size);
    }
    return finish();
  }

  async function upload(transfer) {
    const {ui, path} = transfer;
    ui.state.textContent = "Uploading…";
    ui.progress.hidden = false;
    try {
      while (true) {
        const {status, data} = await (transfer.multipart ? sendMultipart(transfer) : send(transfer));
        if (status === 409) {
          const choice = await conflictChoice(path);
          if (choice === "cancel") {
            ui.state.textContent = "Name conflict.";
            ui.retry.hidden = false;
            return;
          }
          transfer.choice = choice;
          ui.progress.value = 0;
          continue;
        }
        if (status !== 201) throw new Error(data?.error || "Could not upload the file.");
        transfer.batch.remaining.delete(transfer.id);
        for (let number = 1; number <= transfer.partCount; number += 1) partReceipt(transfer, number, null);
        if (transfer.batch.resumable && !transfer.batch.remaining.size) remember(transfer.batch, true);
        ui.state.textContent = data?.skipped ? "Skipped." : "Complete.";
        changed = true;
        return;
      }
    } catch (error) {
      ui.state.textContent = `Failed. ${error.message}`;
      ui.retry.hidden = false;
    } finally {
      ui.progress.hidden = true;
    }
  }

  function fileRecord(file, path) {
    return {kind: "file", path, file, size: file.size};
  }

  async function readHandle(handle, prefix, records) {
    const path = prefix + handle.name;
    if (handle.kind === "file") {
      records.push(fileRecord(await handle.getFile(), path));
    } else {
      records.push({kind: "folder", path});
      for await (const child of handle.values()) await readHandle(child, path + "/", records);
    }
  }

  async function readEntry(entry, prefix, records) {
    const path = prefix + entry.name;
    if (entry.isFile) {
      const file = await new Promise((resolve, reject) => entry.file(resolve, reject));
      records.push(fileRecord(file, path));
      return;
    }
    if (!entry.isDirectory) return;
    records.push({kind: "folder", path});
    const reader = entry.createReader();
    while (true) {
      const children = await new Promise((resolve, reject) => reader.readEntries(resolve, reject));
      if (!children.length) break;
      for (const child of children) await readEntry(child, path + "/", records);
    }
  }

  async function collect(read) {
    notice.textContent = "";
    try {
      await begin(await read());
    } catch (error) {
      if (error.name !== "AbortError") notice.textContent = error.message || "Could not read the selection.";
    }
  }

  const files = panel.querySelector("[data-upload-files]");
  const folders = panel.querySelector("[data-upload-folder]");
  document.querySelector("[data-upload-choose-files]").addEventListener("click", () => files.click());
  document.querySelector("[data-upload-choose-folder]").addEventListener("click", () => {
    if (!window.showDirectoryPicker) {
      // shortcut: the legacy picker lists files only, use the Chrome directory picker for empty folders.
      folders.click();
      return;
    }
    collect(async () => {
      const handle = await window.showDirectoryPicker({mode: "read"});
      const records = [];
      await readHandle(handle, "", records);
      return records;
    });
  });

  for (const input of [files, folders]) {
    input.addEventListener("change", () => {
      const records = Array.from(input.files, (file) => fileRecord(file, file.webkitRelativePath || file.name));
      input.value = "";
      collect(() => records);
    });
  }

  document.addEventListener("dragover", (event) => {
    if (!event.dataTransfer?.types.includes("Files")) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = "copy";
    panel.classList.add("upload-active");
  });
  document.addEventListener("dragleave", (event) => {
    if (!event.relatedTarget) panel.classList.remove("upload-active");
  });
  document.addEventListener("drop", (event) => {
    if (!event.dataTransfer?.types.includes("Files")) return;
    event.preventDefault();
    panel.classList.remove("upload-active");
    const items = Array.from(event.dataTransfer.items, (item) => ({
      entry: item.webkitGetAsEntry?.(), file: item.getAsFile?.(),
    }));
    const fallback = Array.from(event.dataTransfer.files);
    collect(async () => {
      const records = [];
      for (const {entry, file} of items) {
        if (entry) await readEntry(entry, "", records);
        else if (file) records.push(fileRecord(file, file.name));
      }
      return records.length ? records : fallback.map((file) => fileRecord(file, file.name));
    });
  });
})();
