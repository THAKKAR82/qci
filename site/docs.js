// Docs page: code-block headers with copy buttons, a sidebar that follows the scroll, the
// "On this page" list for the current group, and the sidebar drawer on narrow screens.
import { siteLinks } from "./site-config.js";

for (const link of document.querySelectorAll("[data-link]")) {
  const href = siteLinks[link.dataset.link];
  if (href) link.href = href;
}

// Code blocks: a header with the language (or file name) and a copy button.
async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
  } catch {
    const area = document.createElement("textarea");
    area.value = text;
    area.setAttribute("readonly", "");
    area.style.position = "fixed";
    area.style.opacity = "0";
    document.body.append(area);
    area.select();
    document.execCommand("copy");
    area.remove();
  }
}

const copyStatus = document.createElement("p");
copyStatus.className = "visually-hidden";
copyStatus.setAttribute("role", "status");
copyStatus.setAttribute("aria-live", "polite");
document.body.append(copyStatus);

for (const block of document.querySelectorAll(".code")) {
  const head = document.createElement("div");
  head.className = "code-head";
  const label = document.createElement("span");
  label.textContent = block.dataset.file || block.dataset.lang || "";
  const button = document.createElement("button");
  button.type = "button";
  button.className = "code-copy";
  button.textContent = "Copy";
  button.setAttribute("aria-label", `Copy ${label.textContent || "code"}`);
  button.addEventListener("click", async () => {
    await copyText(block.querySelector("code").textContent);
    button.textContent = "Copied";
    copyStatus.textContent = "Copied to clipboard";
    setTimeout(() => {
      button.textContent = "Copy";
      copyStatus.textContent = "";
    }, 1600);
  });
  head.append(label, button);
  block.prepend(head);
}

// Sidebar drawer below the desktop breakpoint.
const sidebar = document.querySelector(".docs-sidebar");
const toggle = document.querySelector(".docs-menu-toggle");
const scrim = document.querySelector(".docs-scrim");
const wide = window.matchMedia("(min-width: 960px)");

function setDrawer(open) {
  toggle.setAttribute("aria-expanded", String(open));
  sidebar.classList.toggle("is-open", open);
  scrim.hidden = !open;
}

toggle.addEventListener("click", () => setDrawer(toggle.getAttribute("aria-expanded") !== "true"));
scrim.addEventListener("click", () => setDrawer(false));
sidebar.addEventListener("click", (event) => {
  if (event.target.closest("a") && !wide.matches) setDrawer(false);
});
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && sidebar.classList.contains("is-open")) {
    setDrawer(false);
    toggle.focus();
  }
});
wide.addEventListener("change", (event) => {
  if (event.matches) setDrawer(false);
});

// Scroll spy: the section whose top has passed the header is current.
const links = [...sidebar.querySelectorAll("a[href^='#']")];
const sections = links.map((a) => document.querySelector(a.getAttribute("href"))).filter(Boolean);
const toc = document.querySelector("[data-toc]");
let current = null;

// "On this page": every section of the current sidebar group, with its subheadings.
function renderToc(link) {
  const group = link.closest(".docs-nav-group");
  toc.replaceChildren();
  for (const a of group.querySelectorAll("a")) {
    const id = a.getAttribute("href");
    const item = document.createElement("a");
    item.href = id;
    item.textContent = a.textContent;
    if (a === link) item.setAttribute("aria-current", "true");
    toc.append(item);
    if (a !== link) continue;
    for (const h3 of document.querySelector(id).querySelectorAll("h3[id]")) {
      const sub = document.createElement("a");
      sub.href = `#${h3.id}`;
      sub.className = "toc-sub";
      sub.textContent = h3.textContent;
      toc.append(sub);
    }
  }
}

function setCurrent(index) {
  if (index === current) return;
  current = index;
  links.forEach((a, i) => (i === index ? a.setAttribute("aria-current", "true") : a.removeAttribute("aria-current")));
  renderToc(links[index]);
}

function update() {
  const offset = parseFloat(getComputedStyle(document.documentElement).getPropertyValue("--header-height")) + 32;
  let index = 0;
  sections.forEach((section, i) => {
    if (section.getBoundingClientRect().top - offset <= 0) index = i;
  });
  // At the very bottom, the last section is current even if its top never reaches the header.
  if (window.innerHeight + window.scrollY >= document.documentElement.scrollHeight - 2) index = sections.length - 1;
  setCurrent(index);
}

let queued = false;
window.addEventListener("scroll", () => {
  if (queued) return;
  queued = true;
  requestAnimationFrame(() => {
    queued = false;
    update();
  });
}, { passive: true });
window.addEventListener("hashchange", update);
update();
