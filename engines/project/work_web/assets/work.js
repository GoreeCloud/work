// SPDX-License-Identifier: AGPL-3.0-only
// Comfort and movement for Work's screens. Every form also works without this file.
(() => {
  "use strict";
  const page = document, body = page.body, root = page.documentElement;
  const calm = matchMedia("(prefers-reduced-motion: reduce)");
  const pause = (time) => new Promise((done) => setTimeout(done, time));
  root.classList.add("js");

  if ("serviceWorker" in navigator && body.dataset.worker) {
    navigator.serviceWorker.register(body.dataset.worker, { scope: body.dataset.scope }).catch(() => {});
  }
  if (body.dataset.kind === "offline") {
    addEventListener("online", () => location.reload());
    return;
  }

  // Dates follow the clock of this device. One reload at most, even when cookies are off.
  const zone = Intl.DateTimeFormat().resolvedOptions().timeZone;
  if (zone && body.dataset.zone && zone !== body.dataset.zone && !page.cookie.includes("work_tz=" + zone)) {
    page.cookie = "work_tz=" + zone + "; path=/; max-age=31536000; samesite=lax; secure";
    if (page.cookie.includes("work_tz=" + zone) && !new URLSearchParams(location.search).has("add")) location.reload();
  }

  // Without a connection the list stays on the screen, and the person is told how old it is.
  let read = new Date();
  const connection = () => {
    const strip = page.getElementById("offline");
    if (!strip) return;
    strip.querySelector("time").textContent = read.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
    strip.hidden = navigator.onLine;
  };
  addEventListener("online", connection);
  addEventListener("offline", connection);
  connection();

  // The sheet opens over the list. Its link still works when this file does not.
  const add = page.getElementById("add"), move = page.getElementById("move");
  const people = () => {
    const place = add.querySelector("select[data-people]");
    if (!place || !place.selectedOptions.length) return;
    const who = place.selectedOptions[0].dataset.people;
    page.getElementById("add-people").classList.toggle("only", who === "Only you");
    page.querySelector("#add-people span").textContent = who === "Only you" ? "Only you will see it." : who + " will see it.";
  };
  const open = (sheet) => {
    if (sheet.open) sheet.close();
    sheet.classList.add("slides");
    sheet.showModal();
  };
  if (add) {
    add.addEventListener("change", people);
    people();
    if (add.open) { open(add); add.querySelector(".title").focus(); }
  }
  if (move) {
    open(move);
    move.addEventListener("cancel", (event) => { event.preventDefault(); move.querySelector("[data-close]").click(); });
  }
  page.addEventListener("click", (event) => {
    if (event.ctrlKey || event.metaKey || event.shiftKey || event.button) return;
    if (event.target.closest("[data-add]") && add) {
      event.preventDefault();
      open(add);
      add.querySelector(".title").focus();
    } else if (event.target.closest("#add [data-close]") || event.target === add) {
      event.preventDefault();
      add.close();
    } else if (event.target.matches(".due input") && event.target.showPicker) {
      try { event.target.showPicker(); } catch { /* The browser shows its own field instead. */ }
    }
  });

  // One press sends a form once.
  page.addEventListener("submit", (event) => {
    if (event.target.dataset.sent) { event.preventDefault(); return; }
    event.target.dataset.sent = "1";
    setTimeout(() => delete event.target.dataset.sent, 4000);
  }, true);

  // Changing a status or a priority saves it. A date is saved when the person is finished with it.
  page.addEventListener("change", (event) => {
    const form = event.target.closest(".facts");
    if (form && event.target.type !== "date") form.requestSubmit();
    else if (form && event.target.validity.valid) form.requestSubmit();
  });

  // Finishing a task. The request leaves at once; the movement never holds it back.
  const middle = (box, size) => [box.left + box.width / 2 - size / 2, box.top + box.height / 2 - size / 2];
  const fly = (from, to, wait = 0, size = 22) => {
    const piece = page.createElement("span");
    piece.className = "fly";
    piece.setAttribute("aria-hidden", "true");
    body.append(piece);
    const [x, y] = middle(from, 22), [u, v] = middle(to, 22), high = y < v ? 0.35 : 0.8;
    return piece.animate([
      { transform: `translate(${x}px,${y}px) scale(${size / 22})`, easing: "cubic-bezier(.4,0,.7,.6)" },
      { transform: `translate(${x + (u - x) * 0.4}px,${y + (v - y) * high}px) scale(.8)`, offset: 0.5, easing: "cubic-bezier(.2,.4,.4,1)" },
      { transform: `translate(${u}px,${v}px) scale(.45)` },
    ], { duration: 520, delay: wait, fill: "backwards" }).finished.catch(() => {}).then(() => piece.remove());
  };
  const celebrate = () => {
    const planner = page.querySelector(".quiet .planner");
    if (!planner || calm.matches) return;
    planner.closest(".quiet").classList.add("fresh");
    const pieces = page.querySelectorAll(".bar .on"), ticks = planner.querySelectorAll(".tk path");
    if (pieces[0] && pieces[0].getBoundingClientRect().width) ticks.forEach((tick, at) => fly(pieces[at % pieces.length].getBoundingClientRect(), tick.getBoundingClientRect(), 120 + at * 180, 16));
  };
  const swap = (html) => {
    const next = new DOMParser().parseFromString(html, "text/html");
    for (const part of [".side", ".list"]) {
      const now = page.querySelector(part), then = next.querySelector(part);
      if (!now || !then) return false;
      now.replaceWith(page.importNode(then, true));
    }
    read = new Date();
    connection();
    return true;
  };
  page.addEventListener("submit", async (event) => {
    const form = event.target, item = form.closest(".rows > li");
    if (!form.matches(".tick") || !item || !window.fetch) return;
    event.preventDefault();
    const finishing = !item.classList.contains("done"), at = [...page.querySelectorAll(".tick button")].indexOf(form.querySelector("button"));
    const wasOpen = page.querySelectorAll(".rows > li:not(.done)").length;
    item.classList.toggle("is-done", finishing);
    item.classList.remove("done");
    const sent = fetch(form.action, { method: "POST", body: new URLSearchParams(new FormData(form)), headers: { Accept: "text/html" }, credentials: "same-origin" });
    sent.catch(() => {});
    try {
      if (finishing && !calm.matches) {
        const place = page.querySelector(".bar i:not(.on)");
        await pause(180);
        if (place && place.getBoundingClientRect().width) {
          await fly(form.querySelector(".box").getBoundingClientRect(), place.getBoundingClientRect());
          place.classList.add("on");
        }
        const high = item.offsetHeight;
        item.style.overflow = "hidden";
        await item.animate([{ height: high + "px", opacity: 1 }, { height: high + "px", opacity: 0, offset: 0.45 }, { height: 0, opacity: 0 }], { duration: 260, easing: "ease-in-out", fill: "forwards" }).finished;
      }
      const reply = await sent;
      const html = await reply.text();
      if (!reply.ok || new URL(reply.url).searchParams.has("notice") || !swap(html)) { location.assign(reply.url); return; }
      const buttons = page.querySelectorAll(".tick button");
      (buttons[Math.min(at, buttons.length - 1)] || page.getElementById("list")).focus({ preventScroll: true });
      if (finishing && wasOpen === 1) celebrate();
    } catch {
      // Nothing was saved: put the task back exactly as it was and say why.
      item.getAnimations().forEach((moving) => moving.cancel());
      item.style.overflow = "";
      item.classList.remove("is-done");
      item.classList.toggle("done", !finishing);
      delete form.dataset.sent;
      if (navigator.onLine) location.reload();
      else connection();
    }
  });
})();
