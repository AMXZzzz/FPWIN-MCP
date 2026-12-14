const button = document.querySelector("[data-copy]");
const commands = document.getElementById("commands");
if (navigator.clipboard && button && commands) {
  let reset;
  button.hidden = false;
  button.addEventListener("click", async () => {
    clearTimeout(reset);
    try {
      await navigator.clipboard.writeText(commands.textContent);
      button.textContent = button.dataset.success;
    } catch {
      button.textContent = button.dataset.failure;
      window.getSelection()?.selectAllChildren(commands);
    }
    reset = setTimeout(() => { button.textContent = button.dataset.copy; }, 2600);
  });
}
