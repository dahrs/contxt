// Chat page: send without reloading, and poll the thread while a reply is on its way.
(function () {
  "use strict";
  const messages = document.getElementById("messages");
  const composer = document.getElementById("composer");
  if (!messages || !composer) return;

  const threadUrl = messages.dataset.threadUrl;
  const input = composer.querySelector("input[name=text]");
  const fetchHeaders = { "X-Requested-With": "fetch" };
  const pollMs = 2500;
  let pollTimer = null;

  function status() {
    const thread = document.getElementById("thread");
    return thread ? thread.dataset.status : "idle";
  }

  function scrollToEnd() {
    messages.scrollTop = messages.scrollHeight;
  }

  function nearEnd() {
    return messages.scrollHeight - messages.scrollTop - messages.clientHeight < 120;
  }

  function schedulePoll() {
    clearTimeout(pollTimer);
    if (status() === "pending") pollTimer = setTimeout(refresh, pollMs);
  }

  async function refresh() {
    try {
      const response = await fetch(threadUrl, { headers: fetchHeaders, cache: "no-store" });
      if (response.ok) {
        const follow = nearEnd();
        messages.innerHTML = await response.text();
        if (follow) scrollToEnd();
      }
    } catch (error) {
      // Offline for a moment: keep polling, the next tick will catch up.
    }
    schedulePoll();
  }

  async function post(url, body) {
    const response = await fetch(url, { method: "POST", body: body, headers: fetchHeaders });
    if (!response.ok) throw new Error("HTTP " + response.status);
  }

  composer.addEventListener("submit", async function (event) {
    event.preventDefault();
    const text = input.value.trim();
    if (!text) return;
    input.value = "";
    try {
      await post(composer.action, new URLSearchParams({ text: text }));
    } catch (error) {
      input.value = text;
      return;
    }
    await refresh();
    scrollToEnd();
    input.focus();
  });

  messages.addEventListener("submit", async function (event) {
    const form = event.target;
    if (!(form instanceof HTMLFormElement) || !form.hasAttribute("data-retry")) return;
    event.preventDefault();
    try {
      await post(form.action);
    } catch (error) {
      return;
    }
    await refresh();
  });

  scrollToEnd();
  schedulePoll();
})();
