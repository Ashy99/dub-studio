import { icon } from "./icons.js";

export function bindTimelineMenu(surface, choices) {
  let menu = null;
  function close() {
    menu?.remove();
    menu = null;
  }
  function open(event, keyboard = false) {
    if (event.target.closest("input, textarea, [contenteditable=true]")) return;
    const cue = event.target.closest("[data-cue]");
    const rect = event.target.getBoundingClientRect();
    const x = keyboard ? rect.left + 8 : event.clientX;
    const y = keyboard ? rect.bottom : event.clientY;
    close();
    const lane = event.target.closest(".character-lane");
    const actions = choices(cue?.dataset.cue, lane?.querySelector(".rail")?.dataset.role);
    if (!actions) return;
    event.preventDefault();
    event.stopPropagation();
    menu = document.createElement("div");
    menu.className = "timeline-menu";
    menu.setAttribute("role", "menu");
    menu.setAttribute("aria-label", "Timeline actions");
    menu.addEventListener("contextmenu", e => e.preventDefault());
    function item(name, activate, role = "menuitem") {
      const button = document.createElement("button");
      button.type = "button";
      button.tabIndex = -1;
      button.setAttribute("role", role);
      button.textContent = name;
      button.onclick = () => { close(); activate(); };
      return button;
    }
    if (actions.count) {
      const label = document.createElement("div");
      label.className = "timeline-menu-label";
      label.textContent = actions.count === 1 ? "Assign voice" : "Assign " + actions.count + " clips to voice";
      menu.append(label);
      const roles = document.createElement("div");
      roles.className = "timeline-menu-roles";
      for (const role of actions.roles) {
        const button = item(role.name, () => actions.assign(role.id), "menuitemradio");
        const swatch = document.createElement("i");
        swatch.className = "swatch";
        swatch.style.setProperty("--role", role.color);
        button.prepend(swatch);
        button.setAttribute("aria-checked", String(role.id === actions.common));
        if (role.id === actions.common) button.insertAdjacentHTML("beforeend", icon("check"));
        roles.append(button);
      }
      menu.append(roles);
    }
    if (actions.harmonise) menu.append(item("Harmonise caption…", actions.harmonise));
    const add = item("Add voice track…", actions.add);
    add.insertAdjacentHTML("afterbegin", icon("plus"));
    menu.append(add);
    if (actions.deleteTrack) {
      const remove = item("Delete voice track", () => {
        actions.focus();
        actions.deleteTrack();
      });
      remove.insertAdjacentHTML("afterbegin", icon("trash"));
      menu.append(remove);
    }
    document.body.append(menu);
    menu.style.left = Math.max(4, Math.min(x, innerWidth - menu.offsetWidth - 4)) + "px";
    menu.style.top = Math.max(4, Math.min(y, innerHeight - menu.offsetHeight - 4)) + "px";
    const buttons = [...menu.querySelectorAll("button")];
    buttons[0].focus({preventScroll:true});
    menu.onkeydown = e => {
      e.stopPropagation();
      const i = buttons.indexOf(document.activeElement);
      const targets = {ArrowDown:(i+1)%buttons.length, ArrowUp:(i+buttons.length-1)%buttons.length, Home:0, End:buttons.length-1};
      if (Object.hasOwn(targets, e.key)) {
        e.preventDefault();
        buttons[targets[e.key]].focus();
      } else if (e.key === "Escape" || e.key === "Tab") {
        if (e.key === "Escape") e.preventDefault();
        close();
        actions.focus();
      }
    };
  }
  surface.addEventListener("contextmenu", e => open(e, !e.clientX && !e.clientY));
  surface.addEventListener("keydown", e => {
    if (e.key === "ContextMenu" || (e.shiftKey && e.key === "F10")) open(e, true);
  });
  document.addEventListener("pointerdown", e => {
    if (menu && !menu.contains(e.target)) close();
  }, true);
  window.addEventListener("blur", close);
  window.addEventListener("resize", close);
  surface.addEventListener("scroll", close, true);
  return open;
}
