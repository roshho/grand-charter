(() => {
  const panel = document.getElementById("indexing-live");
  const error = document.getElementById("indexing-refresh-error");

  async function refresh() {
    try {
      if (document.hidden || panel.contains(document.activeElement)) return;
      const response = await fetch(panel.dataset.statusUrl, {redirect: "error"});
      if (!response.ok) throw new Error("Indexing status is unavailable.");
      const fragment = await response.text();
      if (!panel.contains(document.activeElement)) panel.innerHTML = fragment;
      error.hidden = true;
    } catch {
      error.textContent = "Indexing status could not be refreshed. Check the connection or reload the page.";
      error.hidden = false;
    } finally {
      setTimeout(refresh, 3000);
    }
  }
  setTimeout(refresh, 3000);
})();
