// "Built and working today": a scroll story. On wide screens the step nearest the middle of the
// screen is active, and the pinned panel shows its scene. On phones each step gets its own copy of
// its scene, so nothing depends on scroll position there.

const story = document.querySelector(".story");

if (story) {
  const steps = [...story.querySelectorAll(".story-step")];
  const scenes = [...story.querySelectorAll(".scene")];
  const count = story.querySelector("[data-story-count]");
  const title = story.querySelector("[data-story-title]");
  const wide = window.matchMedia("(min-width: 900px)");
  let active = -1;

  // Phone copies: the step's scene inside its own small dark panel.
  steps.forEach((step, i) => {
    const panel = document.createElement("div");
    panel.className = "step-panel";
    panel.setAttribute("aria-hidden", "true");
    const holder = document.createElement("div");
    holder.className = "story-scenes";
    const copy = scenes[i].cloneNode(true);
    copy.classList.add("is-active");
    holder.append(copy);
    panel.append(holder);
    step.append(panel);
  });

  function activate(index) {
    if (index === active) return;
    active = index;
    steps.forEach((step, i) => step.classList.toggle("is-active", i === index));
    scenes.forEach((scene, i) => scene.classList.toggle("is-active", i === index));
    count.textContent = String(index + 1).padStart(2, "0");
    title.textContent = steps[index].querySelector("h3").textContent;
  }

  function update() {
    if (!wide.matches) return;
    const middle = window.innerHeight / 2;
    let best = 0;
    let bestDistance = Infinity;
    steps.forEach((step, i) => {
      const box = step.getBoundingClientRect();
      const distance = Math.abs(box.top + box.height / 2 - middle);
      if (distance < bestDistance) {
        bestDistance = distance;
        best = i;
      }
    });
    activate(best);
  }

  // Clicking a dimmed step brings it to the middle of the screen.
  steps.forEach((step) => step.addEventListener("click", () => {
    if (!wide.matches || step.classList.contains("is-active")) return;
    step.scrollIntoView({ block: "center", behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
  }));

  window.addEventListener("scroll", update, { passive: true });
  window.addEventListener("resize", update);
  activate(0);
  update();
}
