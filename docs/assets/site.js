// Keep the examples and setup commands readable even if JavaScript is disabled.
function enableChooser(group) {
  const bar = group.querySelector("[role=tablist]");
  const panels = Array.from(group.querySelectorAll("[data-panel]"));
  const tabs = panels.map((panel, index) => {
    const title = panel.querySelector("h3, h4");
    const tab = document.createElement("button");
    tab.type = "button";
    tab.setAttribute("role", "tab");
    tab.id = panel.id + "-tab";
    tab.textContent = title.textContent;
    tab.setAttribute("aria-controls", panel.id);
    panel.setAttribute("role", "tabpanel");
    panel.setAttribute("aria-labelledby", tab.id);
    panel.tabIndex = 0;
    title.hidden = true;
    tab.addEventListener("click", () => select(index));
    tab.addEventListener("keydown", event => {
      let next;
      switch (event.key) {
        case "ArrowRight": next = (index + 1) % panels.length; break;
        case "ArrowLeft": next = (index + panels.length - 1) % panels.length; break;
        case "Home": next = 0; break;
        case "End": next = panels.length - 1; break;
        default: return;
      }
      event.preventDefault();
      select(next);
      tabs[next].focus();
    });
    bar.appendChild(tab);
    return tab;
  });

  function select(index) {
    panels.forEach((panel, i) => {
      const active = i === index;
      panel.hidden = !active;
      tabs[i].tabIndex = active ? 0 : -1;
      tabs[i].setAttribute("aria-selected", String(active));
    });
  }

  select(0);
  bar.hidden = false;
  // A link to a hidden example must select its tab before the browser scrolls.
  panels.forEach((panel, index) => {
    const hash = "#" + panel.id;
    const reveal = () => {
      select(index);
      group.scrollIntoView({ block: "start" });
    };
    if (location.hash === hash) reveal();
    document.querySelectorAll('a[href="' + hash + '"]').forEach(link => {
      link.addEventListener("click", () => select(index));
    });
  });
  window.addEventListener("hashchange", () => {
    const index = panels.findIndex(panel => "#" + panel.id === location.hash);
    if (index !== -1) {
      select(index);
      group.scrollIntoView({ block: "start" });
    }
  });
}

const preview = document.getElementById("install-prompt");
const toggle = document.querySelector('[aria-controls="install-prompt"]');

function showPrompt(show) {
  preview.hidden = !show;
  toggle.setAttribute("aria-expanded", String(show));
}

// Previously cached pages also load this script but have no setup prompt.
if (preview && toggle) {
  showPrompt(location.hash === "#install-prompt");
  toggle.hidden = false;
  toggle.addEventListener("click", () => showPrompt(preview.hidden));
  window.addEventListener("hashchange", () => {
    if (location.hash === "#install-prompt") {
      showPrompt(true);
      preview.scrollIntoView();
    }
  });
}

function enableCopy(button) {
  const panel = button.dataset.copy
    ? document.getElementById(button.dataset.copy)
    : button.closest("[data-panel]");
  const source = panel.querySelector("[data-text]");
  const label = button.querySelector("span");
  const initial = label.textContent;
  let timer;
  button.hidden = false;
  button.addEventListener("click", async () => {
    clearTimeout(timer);
    try {
      await navigator.clipboard.writeText(source.textContent.trim());
      label.textContent = button.dataset.copied || document.body.dataset.copied;
    } catch {
      if (panel === preview) {
        showPrompt(true);
        source.scrollIntoView({ block: "nearest" });
      }
      window.getSelection()?.selectAllChildren(source);
      label.textContent = document.body.dataset.manual;
    }
    timer = setTimeout(() => { label.textContent = initial; }, 2400);
  });
}

document.querySelectorAll("[data-chooser]").forEach(enableChooser);
document.querySelectorAll("[data-copy]").forEach(enableCopy);
document.querySelector("[data-first]")?.addEventListener("click", () => {
  document.querySelector("#examples [role=tab]").click();
});
