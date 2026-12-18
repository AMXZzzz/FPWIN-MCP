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
}

function enableCopy(button) {
  const source = button.closest("[data-panel]").querySelector("[data-text]");
  const label = button.querySelector("span");
  const initial = label.textContent;
  let timer;
  button.hidden = false;
  button.addEventListener("click", async () => {
    clearTimeout(timer);
    try {
      await navigator.clipboard.writeText(source.textContent.trim());
      label.textContent = document.body.dataset.copied;
    } catch {
      window.getSelection()?.selectAllChildren(source);
      label.textContent = document.body.dataset.manual;
    }
    timer = setTimeout(() => { label.textContent = initial; }, 2400);
  });
}

document.querySelectorAll("[data-chooser]").forEach(enableChooser);
document.querySelectorAll("[data-copy]").forEach(enableCopy);
document.querySelector("[data-first]").addEventListener("click", () => {
  document.querySelector("#examples [role=tab]").click();
});
