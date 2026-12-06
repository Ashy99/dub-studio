const textInputs = new Set(["text", "search", "url", "email", "tel", "password"]);

export function bindPlaybackShortcut(toggle, available) {
  let pressed = false;
  const isSpace = (event) => event.key === " " || event.code === "Space";

  window.addEventListener("keydown", (event) => {
    if (event.altKey || event.ctrlKey || event.metaKey ||
        event.shiftKey || event.isComposing || event.keyCode === 229) return;
    const target = event.composedPath()[0];
    if (event.key === "Enter" && target instanceof HTMLInputElement &&
        ["checkbox", "radio"].includes(target.type) && target.matches(":enabled")) {
      event.preventDefault();
      event.stopPropagation();
      if (!event.repeat) target.click();
      return;
    }
    if (!isSpace(event) || !available()) return;
    if (target.isContentEditable || target instanceof HTMLTextAreaElement ||
        (target instanceof HTMLInputElement && textInputs.has(target.type))) return;
    event.preventDefault();
    event.stopPropagation();
    if (!pressed && !event.repeat) toggle(target);
    pressed = true;
  }, true);

  window.addEventListener("keyup", (event) => {
    if (!pressed || !isSpace(event)) return;
    pressed = false;
    event.preventDefault();
    event.stopPropagation();
  }, true);
  window.addEventListener("blur", () => { pressed = false; });
}
