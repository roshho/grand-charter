const folderForm = document.querySelector("[data-create-folder]");
if (folderForm) {
  const dialog = folderForm.closest("dialog");
  const trigger = document.querySelector("[data-new-folder]");
  const cancel = dialog.querySelector("[data-cancel-folder]");
  const submit = dialog.querySelector('button[type="submit"]');
  const error = dialog.querySelector("[data-folder-error]");
  trigger.addEventListener("click", () => dialog.showModal());
  cancel.addEventListener("click", () => dialog.close());
  dialog.addEventListener("cancel", event => {
    if (submit.disabled) event.preventDefault();
  });
  dialog.addEventListener("close", () => {
    folderForm.reset();
    error.textContent = "";
    trigger.focus();
  });
  folderForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (submit.disabled) return;
    error.textContent = "";
    submit.disabled = cancel.disabled = true;
    submit.textContent = "Creating…";
    try {
      const response = await fetch("/api/folders/", {
        method: "POST",
        headers: {"Content-Type": "application/json", "X-CSRFToken": folderForm.elements.csrfmiddlewaretoken.value},
        body: JSON.stringify({parent: folderForm.dataset.createFolder, name: folderForm.elements.name.value}),
      });
      if (response.ok) {
        location.reload();
        return;
      }
      error.textContent = (await response.json()).error;
    } catch {
      error.textContent = "Could not create the folder. Try again.";
    }
    submit.disabled = cancel.disabled = false;
    submit.textContent = "Create folder";
    folderForm.elements.name.focus();
  });
}

const copyLink = document.querySelector("[data-copy-link]");
if (copyLink) {
  const field = document.getElementById("new-guest-url");
  const status = document.querySelector("[data-copy-status]");
  copyLink.hidden = false;
  copyLink.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(field.value);
      status.textContent = "Link copied.";
    } catch {
      field.select();
      status.textContent = "Link selected. Use your keyboard or browser menu to copy it.";
    }
  });
}

const previewDialog = document.querySelector("[data-preview-dialog]");
if (previewDialog?.showModal) {
  const frame = previewDialog.querySelector("[data-preview-frame]");
  const fullPage = previewDialog.querySelector("[data-full-preview]");
  const title = previewDialog.querySelector("h2");
  let trigger;
  document.addEventListener("click", event => {
    const link = event.target.closest("[data-file-preview]");
    if (!link || event.defaultPrevented || event.button !== 0 ||
        event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    trigger = link;
    const url = new URL(link.href);
    title.textContent = link.textContent.trim();
    frame.title = `Preview of ${title.textContent}`;
    fullPage.href = url.href;
    url.searchParams.set("embedded", "1");
    frame.src = url.href;
    previewDialog.showModal();
  });
  previewDialog.addEventListener("close", () => {
    frame.removeAttribute("src");
    trigger?.focus();
  });
}

for (const form of document.querySelectorAll("[data-permission]")) {
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const status = document.querySelector("[data-workspace-status]");
    try {
      const response = await fetch(`/api/items/${form.dataset.permission}/permissions/`, {
        method: "POST",
        headers: {"Content-Type": "application/json", "X-CSRFToken": form.elements.csrfmiddlewaretoken.value},
        body: JSON.stringify({member: form.elements.member.value, access: form.elements.access.value}),
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.error);
      form.closest("tr").querySelector("[data-effective]").textContent = {read: "Read", write: "Write", deny: "No access"}[result.effective];
      status.textContent = "Access updated.";
    } catch (error) {
      status.textContent = error.message || "Could not update access.";
    }
  });
}

async function changeItem(item, action, data, token) {
  while (true) {
    const response = await fetch(`/api/items/${item}/${action}/`, {
      method: "POST",
      headers: {"Content-Type": "application/json", "X-CSRFToken": token},
      body: JSON.stringify(data),
    });
    const result = await response.json().catch(() => ({}));
    if (response.ok) return result;
    if (response.status === 409) {
      if (result.guest_exposure && !data.guest_exposure_accepted) {
        if (!window.confirm(result.error)) return null;
        data.guest_exposure_accepted = true;
        continue;
      }
      if (!result.guest_exposure && !data.choice) {
        if (!window.confirm("This name is taken. Keep both? Cancel to skip.")) return null;
        data.choice = "keep";
        continue;
      }
    }
    throw new Error(result.error || "The item could not be changed.");
  }
}

for (const form of document.querySelectorAll("[data-item-action]")) {
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const action = form.dataset.itemAction;
    const status = document.querySelector("[data-workspace-status]");
    const data = {};
    if (action === "delete") {
      if (!window.confirm("Permanently delete this item and its contents?")) return;
      data.confirm = true;
    }
    if (action === "move") data.folder = form.elements.folder.value;
    if (action === "rename") data.name = form.elements.name.value;
    try {
      const result = await changeItem(form.dataset.item, action, data, form.elements.csrfmiddlewaretoken.value);
      if (!result) return;
      if (result.folder) location.assign(`/?folder=${result.folder}`);
      else location.reload();
    } catch (error) {
      status.textContent = error.message || "The item could not be changed.";
    }
  });
}

const moveItems = document.querySelector("[data-move-items]");
if (moveItems) {
  const status = document.querySelector("[data-workspace-status]");
  let source = null;
  let highlighted = null;
  let moving = false;

  function highlight(target) {
    if (highlighted === target) return;
    highlighted?.classList.remove("drop-target");
    target?.classList.add("drop-target");
    highlighted = target;
  }

  function dropTarget(event) {
    const target = event.target.closest("[data-move-destination]");
    return target?.dataset.moveDestination !== source.dataset.moveItem ? target : null;
  }

  moveItems.addEventListener("dragstart", (event) => {
    const row = event.target.closest("[data-move-item]");
    if (!row) return;
    if (moving) {
      event.preventDefault();
      return;
    }
    source = row;
    event.dataTransfer.effectAllowed = "move";
    event.dataTransfer.setData("application/x-workspace-item", row.dataset.moveItem);
  });
  moveItems.addEventListener("dragend", () => {
    source = null;
    highlight(null);
  });
  document.addEventListener("dragover", (event) => {
    if (!source) return;
    event.preventDefault();
    const target = dropTarget(event);
    event.dataTransfer.dropEffect = target ? "move" : "none";
    highlight(target);
  });
  document.addEventListener("dragleave", (event) => {
    if (highlighted?.contains(event.target) && !highlighted.contains(event.relatedTarget)) highlight(null);
  });
  document.addEventListener("drop", async (event) => {
    if (!source) return;
    event.preventDefault();
    const target = dropTarget(event);
    const row = source;
    source = null;
    highlight(null);
    if (!target) return;

    moving = true;
    status.textContent = "Moving…";
    try {
      const result = await changeItem(row.dataset.moveItem, "move", {folder: target.dataset.moveDestination},
        folderForm.elements.csrfmiddlewaretoken.value);
      if (result?.folder) {
        row.remove();
        moveItems.dispatchEvent(new Event("workspace-items-changed"));
        if (!moveItems.querySelector('input[name="download-item"]')) {
          moveItems.querySelector("[data-empty-folder]").hidden = false;
          moveItems.querySelector(".table-tools").hidden = true;
        }
        status.textContent = `Moved ${result.name}.`;
      } else {
        status.textContent = "Move skipped.";
      }
    } catch (error) {
      status.textContent = error.message || "The item could not be moved.";
    } finally {
      moving = false;
    }
  });
}
