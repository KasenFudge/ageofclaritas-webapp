// Keeps a ticket's conversation current: asks the server for the thread every few seconds and swaps it in.
document.addEventListener("alpine:init", () => {
  const POLL_MS = 8000;

  Alpine.data("ticketThread", () => ({
    lastId: null,
    timer: null,

    init() {
      this.lastId = this.$el.dataset.lastId;
      this.timer = setInterval(() => this.refresh(), POLL_MS);
    },

    destroy() {
      clearInterval(this.timer);
    },

    async refresh() {
      if (document.hidden) return;
      try {
        const response = await fetch(`${this.$el.dataset.url}?after=${this.lastId}`, { headers: { Accept: "text/html" } });
        if (response.status !== 200) return; // 204: nothing new
        const nearBottom = window.innerHeight + window.scrollY >= document.documentElement.scrollHeight - 200;
        this.$el.innerHTML = await response.text();
        this.lastId = response.headers.get("X-Last-Message-Id");
        if (nearBottom) window.scrollTo({ top: document.documentElement.scrollHeight, behavior: "smooth" });
      } catch {
        // Offline for a moment; the next poll tries again.
      }
    },
  }));
});
