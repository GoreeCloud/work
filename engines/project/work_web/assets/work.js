// SPDX-License-Identifier: AGPL-3.0-only
// Comfort and movement for Work's screens. Every form also works without this file.
(() => {
  "use strict";
  const page = document, body = page.body, root = page.documentElement;
  const calm = matchMedia("(prefers-reduced-motion: reduce)");
  const pause = (time) => new Promise((done) => setTimeout(done, time));
  const still = () => calm.matches || "still" in root.dataset;
  root.classList.add("js");

  if ("serviceWorker" in navigator && body.dataset.worker) {
    navigator.serviceWorker.register(body.dataset.worker, { scope: body.dataset.scope }).catch(() => {});
  }
  if (body.dataset.kind === "offline") {
    // This page is the same for everyone, so it takes the look of this browser from the cookie.
    const look = /(?:^|; )work_look=(auto|light|dark)\.([01])([01])/.exec(page.cookie);
    if (look) {
      root.dataset.gcTheme = look[1];
      root.toggleAttribute("data-solid", look[2] === "0");
      root.toggleAttribute("data-still", look[3] === "0");
    }
    // A device often says it is connected a moment before it is. So ask Work itself, and keep asking, less and less often.
    let wait = 1500, timer = 0;
    const again = async () => {
      clearTimeout(timer);
      try {
        if (navigator.onLine && (await fetch(body.dataset.probe, { cache: "no-store" })).ok) { location.reload(); return; }
      } catch { /* Not yet. */ }
      timer = setTimeout(again, wait);
      wait = Math.min(wait * 2, 30000);
    };
    addEventListener("online", () => { wait = 1500; again(); });
    timer = setTimeout(again, wait);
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
  function chips() {
    add.querySelectorAll(".chip").forEach((chip) => {
      const field = chip.querySelector("select, input");
      chip.classList.toggle("picked", field.name !== "state" ? !["", "none"].includes(field.value) : field.selectedOptions.length > 0);
      if (field.type === "date") chip.querySelector("b").textContent = field.value ? new Date(field.value + "T12:00").toLocaleDateString("en-US", { month: "short", day: "numeric" }) : "Date";
    });
  }
  const open = (sheet) => {
    if (sheet.open) sheet.close();
    sheet.classList.add("slides");
    sheet.showModal();
  };
  if (add) {
    // Steps, people and labels belong to a project, so another project brings its own.
    add.addEventListener("change", async (event) => {
      const choice = event.target.closest("[data-again]");
      if (!choice) return;
      const to = new URL(choice.dataset.again, location.href);
      to.searchParams.set("to", choice.value);
      try {
        const reply = await fetch(to, { headers: { Accept: "text/html" }, credentials: "same-origin" });
        const fresh = reply.ok && new DOMParser().parseFromString(await reply.text(), "text/html");
        for (const part of ["#add-chips", "#add-people", ".in-project .pic"]) add.querySelector(part).replaceWith(page.importNode(fresh.querySelector("#add " + part), true));
        chips();
      } catch { /* The form still works: what belonged to the other project is then left out. */ }
    });
    // A chosen chip is filled. The date shows as people write it, and the browser's own picker opens over it.
    add.addEventListener("input", chips);
    chips();
    if (add.open) { open(add); add.querySelector(".title").focus(); }
  }
  if (move) {
    open(move);
    move.addEventListener("cancel", (event) => { event.preventDefault(); move.querySelector("[data-close]").click(); });
  }
  page.addEventListener("click", (event) => {
    if (event.ctrlKey || event.metaKey || event.shiftKey || event.button) return;
    const more = event.target.closest("[data-add]");
    if (more && add) {
      event.preventDefault();
      const step = add.querySelector("[name=state]");
      if (step && more.dataset.step) step.value = more.dataset.step;
      open(add);
      add.querySelector(".title").focus();
    } else if (event.target.closest("#add [data-close]") || event.target === add) {
      event.preventDefault();
      add.close();
    } else if (event.target.matches(".chip [type=date]") && event.target.showPicker) {
      try { event.target.showPicker(); } catch { /* The browser shows its own field instead. */ }
    }
  });

  // A small menu closes when the person looks elsewhere.
  const menus = () => page.querySelectorAll(".pick[open]");
  page.addEventListener("click", (event) => menus().forEach((menu) => { if (!menu.contains(event.target)) menu.open = false; }));
  page.addEventListener("keydown", (event) => {
    if (event.key === "Escape") menus().forEach((menu) => { menu.open = false; menu.querySelector("summary").focus(); });
    else if (event.key === "Enter" && (event.ctrlKey || event.metaKey) && event.target.closest(".say-it")) event.target.form.requestSubmit();
  });

  // A choice in the settings is saved at once. The button for it is only there without this file.
  page.addEventListener("change", (event) => {
    const form = event.target.closest("[data-instant]");
    if (form && !(event.target.name === "follow" && event.target.value === "fixed")) form.requestSubmit();
  });
  const size = page.querySelector("[data-screen]");
  if (size) size.value = Math.round(innerWidth) + " x " + Math.round(innerHeight);

  // The short name follows the name until the person writes one. The server picks the same one when it is left empty.
  const called = page.querySelector("[data-name]"), key = page.querySelector("[data-key]");
  if (called && key) {
    let own = key.value !== "";
    const suggest = (name) => {
      const words = name.toUpperCase().split(/\s+/).map((word) => word.replace(/[^A-Z0-9]/g, "")).filter(Boolean);
      const short = words.length > 2 ? words.map((word) => word[0]).join("").slice(0, 5) : (words[0] || "").slice(0, 4);
      return !short || /^[A-Z]/.test(short) ? short : ("P" + short).slice(0, 5);
    };
    const show = () => { page.querySelector("[data-first]").textContent = key.value.toUpperCase() || "WEB"; };
    const follow = () => { if (!own) key.value = suggest(called.value); show(); };
    called.addEventListener("input", follow);
    follow();  // Someone may have typed before this file arrived.
    key.addEventListener("input", () => { own = key.value !== ""; show(); });
  }

  // The steps of a project can be dragged by their handle. Every move is also a button inside the step.
  const steps = page.getElementById("steps");
  steps?.addEventListener("pointerdown", (event) => {
    const grip = event.target.closest(".grip"), item = grip?.closest("li");
    if (!item || event.button) return;
    const before = [...steps.children], start = event.clientY;
    let moved = false;
    const go = (now) => {
      if (!moved && Math.abs(now.clientY - start) < 6) return;
      moved = true;
      item.classList.add("lifted");
      const other = [...steps.children].find((one) => { const box = one.getBoundingClientRect(); return one !== item && now.clientY > box.top && now.clientY < box.bottom; });
      if (!other) return;
      const box = other.getBoundingClientRect(), after = now.clientY > box.top + box.height / 2;
      if (after ? other.nextElementSibling !== item : other.previousElementSibling !== item) other[after ? "after" : "before"](item);
    };
    const end = () => {
      grip.removeEventListener("pointermove", go);
      item.classList.remove("lifted");
      if (!moved) return;
      grip.addEventListener("click", (click) => click.preventDefault(), { once: true });
      if ([...steps.children].some((one, at) => one !== before[at])) {
        const form = page.getElementById("order");
        form.elements.order.value = [...steps.children].map((one) => one.dataset.step).join(",");
        form.requestSubmit();
      }
    };
    grip.setPointerCapture(event.pointerId);
    grip.addEventListener("pointermove", go);
    grip.addEventListener("pointerup", end, { once: true });
    grip.addEventListener("pointercancel", end, { once: true });
  });

  // A tip points at the real control. That control keeps working, and using it counts as having seen the tip.
  const tip = page.getElementById("tip");
  if (tip) {
    const aims = { 1: () => [...page.querySelectorAll("[data-add]")], 2: () => [...page.querySelectorAll(".list .rows > li:not(.done) .tick .st")], 3: () => [...page.querySelectorAll(".t-drafts, .p-drafts a")] };
    const seen = (thing) => thing.getClientRects().length > 0, number = tip.dataset.tip, tone = tip.dataset.tone;
    const spot = page.createElement("div"), lead = page.createElementNS("http://www.w3.org/2000/svg", "svg"), dots = page.createElementNS("http://www.w3.org/2000/svg", "path");
    const targets = () => { return aims[number]().filter(seen).slice(0, 1); };
    spot.className = "spot c-" + tone;
    lead.setAttribute("class", "lead c-" + tone);
    lead.setAttribute("aria-hidden", "true");
    lead.append(dots);
    const away = () => { tip.remove(); spot.remove(); lead.remove(); };
    const place = () => {
      const all = targets();
      if (!all.length || !tip.isConnected) { away(); return; }
      const boxes = all.map((thing) => thing.getBoundingClientRect()), wide = innerWidth >= 900, room = number === "2" ? 9 : number === "3" ? 8 : 5;
      const box = { left: Math.min(...boxes.map((b) => b.left)) - room, right: Math.max(...boxes.map((b) => b.right)) + room, top: Math.min(...boxes.map((b) => b.top)) - room - (number === "3" ? 5 : 0), bottom: Math.max(...boxes.map((b) => b.bottom)) + room };
      spot.style.cssText = `left:${box.left}px;top:${box.top}px;width:${box.right - box.left}px;height:${box.bottom - box.top}px;box-sizing:border-box;border-radius:${number === "1" && !wide ? 30 : 16}px`;
      const high = tip.offsetHeight, below = innerHeight - box.bottom > high + 40, gap = number === "2" ? 24 : 30, top = below ? box.bottom + gap : Math.max(8, box.top - high - gap - 10);
      const across = tip.offsetWidth, left = wide && number !== "1" ? Math.min(box.left + 46, innerWidth - across - 16) : innerWidth - across;
      tip.classList.toggle("free", wide && number !== "1");
      tip.style.cssText = `top:${top}px;bottom:auto;left:${left}px;right:auto`;
      const x = Math.max(left + 24, Math.min((box.left + box.right) / 2, innerWidth - 24)), from = below ? box.bottom + 7 : box.top - 7, to = below ? top : top + high;
      dots.setAttribute("d", number === "2" && below ? `M${(box.left + box.right) / 2 + 2} ${from} q0 ${top - from + 14} ${left - (box.left + box.right) / 2 - 6} ${top - from + 26}` : `M${x} ${from} V${to}`);
    };
    body.append(spot, lead);
    const first = targets()[0];
    if (first) {
      const box = first.getBoundingClientRect();
      if (box.top < 0 || box.bottom > innerHeight - 110) first.scrollIntoView({ block: "center" });
    }
    place();
    addEventListener("resize", place);
    addEventListener("scroll", place, { passive: true });
    page.fonts?.ready.then(place);
    page.addEventListener("keydown", (event) => { if (event.key === "Escape") away(); });
    page.addEventListener("click", (event) => {
      if (!tip.isConnected || tip.contains(event.target) || !event.isTrusted) return;
      const used = aims[number]().some((thing) => (thing.closest("a, button") || thing).contains(event.target));
      if (used) {
        const form = tip.querySelector("form"), data = new URLSearchParams(new FormData(form));
        data.set("go", "next");
        fetch(form.action, { method: "POST", body: data, headers: { Accept: "text/html" }, credentials: "same-origin", keepalive: true, redirect: "manual" }).catch(() => {});
      } else {
        // The page is dimmed, so a tap on it only puts the tip away. It comes back the next time.
        event.preventDefault();
        event.stopPropagation();
      }
      away();
    }, true);
  }

  // A page that takes its time shows where it is going.
  const waiting = page.getElementById("waiting");
  let timer = 0;
  if (waiting) {
    page.addEventListener("click", (event) => {
      const to = event.target.closest(".places a, .dock li a, .tabs a, .side-groups a, .proj");
      if (!to || event.defaultPrevented || event.ctrlKey || event.metaKey || event.shiftKey || event.button) return;
      clearTimeout(timer);
      timer = setTimeout(() => {
        waiting.querySelector("h2").textContent = (to.querySelector(".proj-name, span:not(.sr, .pic, .pic *)") || to).textContent.trim();
        waiting.hidden = false;
        page.getElementById("waiting-words").textContent = "One moment";
      }, 400);
    });
    addEventListener("pageshow", () => { clearTimeout(timer); waiting.hidden = true; });
  }

  // One press sends a form once.
  page.addEventListener("submit", (event) => {
    if (event.target.dataset.sent) { event.preventDefault(); return; }
    event.target.dataset.sent = "1";
    setTimeout(() => delete event.target.dataset.sent, 4000);
  }, true);

  // Finishing an item. The request leaves at once; the movement never holds it back.
  const celebrate = () => {
    const planner = page.querySelector(".quiet .planner");
    if (!planner || still()) return;
    planner.closest(".quiet").classList.add("fresh");
  };
  const swap = (html) => {
    const next = new DOMParser().parseFromString(html, "text/html");
    for (const part of [".side", ".list", ".beside"]) {
      const now = page.querySelector(part), then = next.querySelector(part);
      if (!now && !then) continue;
      if (!now || !then) return false;
      now.replaceWith(page.importNode(then, true));
    }
    read = new Date();
    connection();
    board();
    return true;
  };
  // The board: the names above it follow the column in view, and a mouse can carry an item to another step.
  let watching;
  function board() {
    const lanes = page.getElementById("board");
    watching?.disconnect();
    if (!lanes) return;
    const names = [...page.querySelectorAll(".board-nav a")], name = (id) => names.find((one) => one.hash === "#" + id);
    const mark = (lane) => names.forEach((one) => { if (one === name(lane.id)) one.setAttribute("aria-current", "true"); else one.removeAttribute("aria-current"); });
    watching = new IntersectionObserver((seen) => seen.forEach((one) => { if (one.isIntersecting) mark(one.target); }), { root: lanes, threshold: 0.75 });
    lanes.querySelectorAll(".lane").forEach((lane) => watching.observe(lane));
    const first = lanes.querySelector(".k-half:has(.slips > li)") || lanes.querySelector(".lane:has(.slips > li)");
    if (first && innerWidth < 900) { lanes.scrollLeft = first.offsetLeft - lanes.offsetLeft - 14; mark(first); }
  }
  page.addEventListener("click", (event) => {
    const to = event.target.closest(".board-nav a"), lanes = page.getElementById("board");
    if (!to || !lanes) return;
    event.preventDefault();
    lanes.scrollTo({ left: page.getElementById(to.hash.slice(1)).offsetLeft - lanes.offsetLeft - 14, behavior: still() ? "auto" : "smooth" });
  });
  page.addEventListener("pointerdown", (event) => {
    const item = event.target.closest(".slips > li");
    if (!item || event.button || event.pointerType !== "mouse") return;
    const from = item.closest(".lane"), box = item.getBoundingClientRect(), dx = event.clientX - box.left, dy = event.clientY - box.top;
    let ghost, over;
    const go = (now) => {
      if (!ghost && Math.hypot(now.clientX - event.clientX, now.clientY - event.clientY) < 7) return;
      if (!ghost) {
        ghost = item.cloneNode(true);
        ghost.className = "ghost";
        ghost.setAttribute("aria-hidden", "true");
        ghost.style.width = box.width + "px";
        body.append(ghost);
        item.classList.add("held");
        root.classList.add("carrying");
      }
      ghost.style.transform = `translate(${now.clientX - dx}px,${now.clientY - dy}px)`;
      const lane = page.elementFromPoint(now.clientX, now.clientY)?.closest(".lane");
      if (lane !== over) { over?.classList.remove("over"); over = lane; if (lane !== from) lane?.classList.add("over"); }
    };
    const end = async (now) => {
      removeEventListener("pointermove", go);
      removeEventListener("pointerup", end);
      removeEventListener("pointercancel", end);
      if (!ghost) return;
      addEventListener("click", (click) => { click.preventDefault(); click.stopPropagation(); }, { once: true, capture: true });
      setTimeout(() => dispatchEvent(new Event("click")), 60);  // Uses up the line above when no click follows.
      root.classList.remove("carrying");
      over?.classList.remove("over");
      ghost.remove();
      if (now.type !== "pointerup" || !over || over === from) { item.classList.remove("held"); return; }
      const form = page.getElementById("dropped");
      form.action = item.dataset.move;
      form.elements.version.value = item.dataset.version;
      form.elements.state.value = over.dataset.state;
      over.querySelector(".slips").prepend(item);
      item.classList.remove("held");
      try {
        const reply = await fetch(form.action, { method: "POST", body: new URLSearchParams(new FormData(form)), headers: { Accept: "text/html" }, credentials: "same-origin" });
        if (!reply.ok || new URL(reply.url).searchParams.has("notice") || body.classList.contains("has-task") || !swap(await reply.text())) location.assign(reply.url);
      } catch {
        from.querySelector(".slips").append(item);
        if (navigator.onLine) location.reload();
        else connection();
      }
    };
    addEventListener("pointermove", go);
    addEventListener("pointerup", end);
    addEventListener("pointercancel", end);
  });
  page.addEventListener("dragstart", (event) => { if (event.target.closest(".slips")) event.preventDefault(); });
  board();

  page.addEventListener("submit", async (event) => {
    const form = event.target, item = form.closest(".rows > li");
    if (!form.matches(".list .tick") || !item || !window.fetch) return;
    event.preventDefault();
    const finishing = !item.classList.contains("done"), at = [...page.querySelectorAll(".tick button")].indexOf(form.querySelector("button"));
    const wasOpen = page.querySelectorAll(".rows > li:not(.done)").length;
    const icon = form.querySelector(".st"), done = finishing && page.getElementById("done-step").content.firstElementChild.cloneNode(true);
    if (done) icon.replaceWith(done);
    item.classList.toggle("is-done", finishing);
    item.classList.remove("done");
    const sent = fetch(form.action, { method: "POST", body: new URLSearchParams(new FormData(form)), headers: { Accept: "text/html" }, credentials: "same-origin" });
    sent.catch(() => {});
    try {
      if (finishing && !still()) {
        await pause(340);
        const high = item.offsetHeight;
        item.style.overflow = "hidden";
        await item.animate([{ height: high + "px", opacity: 1 }, { height: high + "px", opacity: 0, offset: 0.45 }, { height: 0, opacity: 0 }], { duration: 260, easing: "ease-in-out", fill: "forwards" }).finished;
      }
      const reply = await sent;
      const html = await reply.text();
      if (!reply.ok || new URL(reply.url).searchParams.has("notice") || !swap(html)) { location.assign(reply.url); return; }
      const buttons = page.querySelectorAll(".tick button");
      (buttons[Math.min(at, buttons.length - 1)] || page.getElementById("list")).focus({ preventScroll: true });
      if (finishing && wasOpen === 1 && body.dataset.kind === "yours") celebrate();
    } catch {
      // Nothing was saved: put the item back exactly as it was and say why.
      item.getAnimations().forEach((moving) => moving.cancel());
      item.style.overflow = "";
      if (done) done.replaceWith(icon);
      item.classList.remove("is-done");
      item.classList.toggle("done", !finishing);
      delete form.dataset.sent;
      if (navigator.onLine) location.reload();
      else connection();
    }
  });
})();
