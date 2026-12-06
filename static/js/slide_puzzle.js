// The board on a puzzle ticket. The server owns the rules; this only shows its state and sends moves.
document.addEventListener("alpine:init", () => {
  const SIZE = 4;
  const POLL_MS = 8000;

  Alpine.data("slidePuzzle", () => ({
    state: JSON.parse(document.getElementById("slide-puzzle-state").textContent),
    selected: null,
    busy: false,
    error: "",
    timer: null,

    init() {
      this.timer = setInterval(() => this.refresh(), POLL_MS);
    },

    destroy() {
      clearInterval(this.timer);
    },

    get canMove() {
      return this.state.isPlayer && !this.state.locked && this.state.movesLeft > 0;
    },

    // Only a piece sharing an edge with the gap can slide; the server checks this again.
    get canSlide() {
      if (this.selected === null) return false;
      const gap = this.state.cells.indexOf(null);
      const rows = Math.abs(Math.floor(gap / SIZE) - Math.floor(this.selected / SIZE));
      const columns = Math.abs((gap % SIZE) - (this.selected % SIZE));
      return rows + columns === 1;
    },

    label(index) {
      const place = `row ${Math.floor(index / SIZE) + 1}, column ${(index % SIZE) + 1}`;
      return this.state.cells[index] ? `Piece in ${place}` : `Gap in ${place}`;
    },

    formatTime(iso) {
      return new Date(iso).toLocaleString([], { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
    },

    select(index) {
      this.error = "";
      this.selected = this.selected === index ? null : index;
    },

    apply(state) {
      // Someone else moved, so the selected cell may now hold a different piece.
      if (state.version !== this.state.version) this.selected = null;
      this.state = state;
    },

    async refresh() {
      if (this.busy || document.hidden) return;
      try {
        const response = await fetch(this.$root.dataset.stateUrl, { headers: { Accept: "application/json" } });
        if (!response.ok || response.redirected) return;
        const state = await response.json();
        // A move sent while this was in flight has newer news.
        if (!this.busy && state.version >= this.state.version) this.apply(state);
      } catch {
        // Offline for a moment; the next poll tries again.
      }
    },

    async move(kind) {
      if (this.selected === null || this.busy) return;
      this.busy = true;
      this.error = "";
      // Sending the version lets the server refuse a move made on an out-of-date board.
      const body = new URLSearchParams({ kind, cell: this.selected, version: this.state.version });
      const token = this.$root.querySelector("[name=csrfmiddlewaretoken]").value;
      try {
        const response = await fetch(this.$root.dataset.moveUrl, { method: "POST", headers: { "X-CSRFToken": token }, body });
        const data = await response.json();
        this.apply(data.state);
        this.error = data.error || "";
        this.selected = null;
      } catch {
        this.error = "That move couldn't be sent. Reload the page and try again.";
      } finally {
        this.busy = false;
      }
    },
  }));
});
