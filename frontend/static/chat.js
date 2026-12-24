// Chat page: send without reloading, and poll the thread while a reply is on its way.
(function () {
  "use strict";
  const messages = document.getElementById("messages");
  const composer = document.getElementById("composer");
  if (!messages || !composer) return;

  const threadUrl = messages.dataset.threadUrl;
  const input = composer.querySelector("textarea[name=text]");
  const fetchHeaders = { "X-Requested-With": "fetch" };
  const pollMs = 2500;
  let pollTimer = null;
  let sending = false;
  // Whether the view follows the latest message: true until the reader scrolls up.
  let stuck = true;

  function thread() {
    return document.getElementById("thread");
  }

  function status() {
    const current = thread();
    return current ? current.dataset.status : "idle";
  }

  // A reply on its way, or reading help or a photo still being added to the messages.
  function waiting() {
    const current = thread();
    return (
      status() === "pending" ||
      (current !== null && (current.dataset.readings === "pending" || current.dataset.photos === "pending"))
    );
  }

  // The subject can change mid-conversation; the thread carries the current one.
  function updateTopic() {
    const current = thread();
    const tag = document.getElementById("topic-tag");
    if (current && tag && current.dataset.topic) tag.textContent = current.dataset.topic;
  }

  function scrollToEnd() {
    messages.scrollTop = messages.scrollHeight;
    stuck = true;
  }

  function nearEnd() {
    return messages.scrollHeight - messages.scrollTop - messages.clientHeight < 120;
  }

  // The box grows with what's typed, up to a limit set in the stylesheet.
  function fitInput() {
    input.style.height = "auto";
    input.style.height = input.scrollHeight + "px";
  }

  function schedulePoll() {
    clearTimeout(pollTimer);
    if (waiting()) pollTimer = setTimeout(refresh, pollMs);
  }

  async function refresh() {
    try {
      const response = await fetch(threadUrl, { headers: fetchHeaders, cache: "no-store" });
      if (response.ok) {
        const follow = stuck;
        messages.innerHTML = await response.text();
        if (follow) scrollToEnd();
        updateTopic();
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

  // Show the message straight away; the next refresh replaces it with the stored one.
  function showSending(text) {
    const current = thread();
    if (!current) return null;
    const bubble = document.createElement("div");
    bubble.className = "bubble user group-start group-end sending";
    bubble.textContent = text;
    current.appendChild(bubble);
    scrollToEnd();
    return bubble;
  }

  async function send() {
    const text = input.value.trim();
    if (!text || sending) return;
    sending = true;
    input.value = "";
    fitInput();
    const bubble = showSending(text);
    try {
      await post(composer.action, new URLSearchParams({ text: text }));
    } catch (error) {
      if (bubble) bubble.remove();
      input.value = text;
      fitInput();
      composer.classList.add("send-failed");
      setTimeout(function () { composer.classList.remove("send-failed"); }, 2500);
      sending = false;
      return;
    }
    sending = false;
    await refresh();
    scrollToEnd();
  }

  composer.addEventListener("submit", function (event) {
    event.preventDefault();
    send();
    input.focus();
  });

  // Enter sends, Shift+Enter starts a new line. Not while an input method (e.g. Japanese kana-to-kanji)
  // is composing: there Enter confirms the conversion.
  input.addEventListener("keydown", function (event) {
    if (event.key !== "Enter" || event.shiftKey || event.isComposing || event.keyCode === 229) return;
    event.preventDefault();
    send();
  });
  input.addEventListener("input", fitInput);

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

  // Keep the latest message just above the box when the space shrinks or grows - the on-screen keyboard
  // opening, the box growing with what's typed - unless the reader has scrolled up.
  messages.addEventListener("scroll", function () { stuck = nearEnd(); }, { passive: true });
  if (window.ResizeObserver) {
    new ResizeObserver(function () { if (stuck) scrollToEnd(); }).observe(messages);
  }
  // Browsers that put the keyboard over the page instead of resizing it (iOS): size the chat to what's
  // visible above it, and undo the page scroll they use to bring the box into view.
  const viewport = window.visualViewport;
  if (viewport) {
    const fitViewport = function () {
      if (viewport.scale > 1.01) return; // pinch-zoomed: leave the layout alone
      document.documentElement.style.setProperty("--app-height", viewport.height + "px");
      if (window.scrollY) window.scrollTo(0, 0);
    };
    viewport.addEventListener("resize", fitViewport);
    fitViewport();
  }

  // Opening the on-screen keyboard by itself would cover the conversation on a phone.
  if (window.matchMedia("(pointer: fine)").matches) input.focus();
  scrollToEnd();
  schedulePoll();
})();
