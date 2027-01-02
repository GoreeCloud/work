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

  // A choice in the settings is saved at once. The button for it is only there without this file.
  page.addEventListener("change", (event) => {
    const form = event.target.closest("[data-instant]");
    if (form && !(event.target.name === "follow" && event.target.value === "fixed")) form.requestSubmit();
  });
  const size = page.querySelector("[data-screen]");
  if (size) size.value = Math.round(innerWidth) + " x " + Math.round(innerHeight);

  // The guide: Enter goes to the next line, and the last step offers to install Work where the browser can.
  page.querySelectorAll(".things input").forEach((field, at, all) => field.addEventListener("keydown", (event) => {
    if (event.key !== "Enter" || event.isComposing || !field.value.trim() || !all[at + 1]) return;
    event.preventDefault();
    all[at + 1].focus();
  }));
  const install = page.getElementById("install");
  if (install) {
    const byHand = page.getElementById("by-hand"), later = page.getElementById("later");
    if (matchMedia("(display-mode: standalone)").matches) byHand.hidden = true;
    addEventListener("beforeinstallprompt", (offer) => {
      offer.preventDefault();
      byHand.hidden = true;
      install.textContent = install.dataset.ready;
      later.textContent = later.dataset.ready;
      later.value = "next";
      install.addEventListener("click", (event) => {
        event.preventDefault();
        offer.prompt();
        offer.userChoice.finally(() => later.click());
      }, { once: true });
    });
  }

  // A tip points at the real control. That control keeps working, and using it counts as having seen the tip.
  const tip = page.getElementById("tip");
  if (tip) {
    const aims = { 1: () => [...page.querySelectorAll("[data-add]")], 2: () => [".s-due ", ""].flatMap((part) => [...page.querySelectorAll(part + ".rows > li:not(.done) .tick .box")]), 3: () => [...page.querySelectorAll(".tabs a:not(.t-all)")] };
    const seen = (thing) => thing.getClientRects().length > 0, number = tip.dataset.tip, area = ["you", "work", "family"][number - 1];
    const spot = page.createElement("div"), lead = page.createElementNS("http://www.w3.org/2000/svg", "svg"), dots = page.createElementNS("http://www.w3.org/2000/svg", "path");
    const targets = () => { const all = aims[number]().filter(seen); return number === "3" ? all : all.slice(0, 1); };
    spot.className = "spot r-" + area;
    lead.setAttribute("class", "lead r-" + area);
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
      const to = event.target.closest(".places a, .dock li a, .tabs a, .side-groups a");
      if (!to || event.defaultPrevented || event.ctrlKey || event.metaKey || event.shiftKey || event.button) return;
      clearTimeout(timer);
      timer = setTimeout(() => {
        waiting.querySelector("h2").textContent = (to.closest(".tabs") ? page.querySelector("h1") : to.querySelector("span:not(.sr)")).textContent.trim();
        const day = waiting.querySelector(".top p");
        day.hidden = waiting.querySelector("h2").textContent !== "Today";
        day.textContent = new Date().toLocaleDateString("en-US", { weekday: "long", month: "long", day: "numeric" });
        waiting.hidden = false;
        page.getElementById("waiting-words").textContent = "Getting your tasks";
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
    if (!planner || still()) return;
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
      if (finishing && !still()) {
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
