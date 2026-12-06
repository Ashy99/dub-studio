// Two rows fit in a character lane; additional rows scroll inside that lane.
export const SLOT_STEP = 28;
export const slotTop = slot => 4 + slot * SLOT_STEP;

const byTime = (a, b) => a.start - b.start || a.id.localeCompare(b.id);
const validSlot = slot => Number.isInteger(slot) && slot >= 0 && slot < 2000;
const fits = (row, cue) => !row?.some(other =>
  other.id !== cue.id && other.end > cue.start && other.start < cue.end);

function chooseSlot(rows, cue, preferred) {
  if (validSlot(preferred) && fits(rows[preferred], cue)) return preferred;
  const free = rows.findIndex(row => fits(row, cue));
  return free < 0 ? rows.length : free;
}

function insert(rows, cue, slot) {
  (rows[slot] ??= []).push(cue);
}

export class OverlapLayout {
  constructor() {
    this.previous = new Map();
    this.roles = new Map();
  }

  update(project) {
    if (project.id !== this.projectId) this.previous.clear();
    this.projectId = project.id;
    this.roles.clear();
    const next = new Map(), residents = [], restored = [], moving = [];
    for (const cue of [...project.cues].sort(byTime)) {
      const old = this.previous.get(cue.id);
      if (old?.role === cue.role && old.start === cue.start && old.end === cue.end
          && old.slot === cue.timelineSlot) residents.push(cue);
      else if (validSlot(cue.timelineSlot) && (!old || old.cue !== cue)) restored.push(cue);
      else moving.push(cue);
    }
    // Existing positions get first choice. A moved line must find room around
    // them, even when its new start comes earlier than every resident line.
    for (const cue of [...residents, ...restored, ...moving]) {
      if (!this.roles.has(cue.role)) this.roles.set(cue.role, []);
      const rows = this.roles.get(cue.role);
      const old = this.previous.get(cue.id);
      const crossing = old?.cue === cue && old.role !== cue.role && old.slot === cue.timelineSlot;
      const slot = chooseSlot(rows, cue, crossing ? undefined : cue.timelineSlot);
      cue.timelineSlot = slot;
      const item = { cue, id: cue.id, role: cue.role, start: cue.start, end: cue.end, slot };
      next.set(cue.id, item);
      insert(rows, item, slot);
    }
    this.previous = next;
  }

  levels(role) {
    return this.roles.get(role)?.length || 1;
  }

  dropSlot(cue, role, start, end) {
    return chooseSlot(this.roles.get(role) || [], { id: cue.id, start, end },
      role === cue.role ? cue.timelineSlot : undefined);
  }

  dropSlots(cues, role, delta) {
    const ids = new Set(cues.map(c => c.id)), slots = new Map(), targets = new Map();
    const ordered = [...cues].sort(byTime);
    // A group dragged vertically can already contain residents of the target.
    // Protect those stationary lines just as update() does on drop.
    if (delta === 0 && role) ordered.sort((a, b) => Number(b.role === role) - Number(a.role === role));
    for (const cue of ordered) {
      const dest = role ?? cue.role;
      if (!targets.has(dest)) targets.set(dest,
        (this.roles.get(dest) || []).map(row => row.filter(c => !ids.has(c.id))));
      const rows = targets.get(dest);
      const moved = { id: cue.id, start: Math.round((cue.start + delta) * 1000) / 1000,
        end: Math.round((cue.end + delta) * 1000) / 1000 };
      const slot = chooseSlot(rows, moved, dest === cue.role ? cue.timelineSlot : undefined);
      insert(rows, moved, slot);
      slots.set(cue.id, slot);
    }
    return slots;
  }
}
