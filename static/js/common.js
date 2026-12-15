const CONNECTION_CHECK_INTERVAL_SEC = 1;
const CONNECTION_CHECK_TIMEOUT_SEC = 3;
const THEME_STORAGE_KEY = "PBL:theme";

document.addEventListener("alpine:init", () => {
  Alpine.store("role", {
    role: "",

    get label() {
      return (
        {
          admin: "管理者",
          viewer: "閲覧者",
        }[this.role] ?? ""
      );
    },

    init() {
      this.role = document.body?.dataset.userRole ?? "";
    },
  });

  Alpine.store("polling", {
    isConnected: false,
    tasks: {},

    init() {
      if (document.body.classList.contains("page-login")) {
        return;
      }

      this.startConnectionMonitoring();
    },

    startConnectionMonitoring() {
      const poll = async () => {
        await this.checkConnection();
        setTimeout(poll, CONNECTION_CHECK_INTERVAL_SEC * 1000);
      };

      poll();
    },

    async checkConnection() {
      const controller = new AbortController();
      const timeout = setTimeout(() => controller.abort(), CONNECTION_CHECK_TIMEOUT_SEC * 1000);

      try {
        const res = await fetch("/api/health", {
          cache: "no-store",
          signal: controller.signal,
        });

        if (!res.ok) {
          throw new Error();
        }

        const wasConnected = this.isConnected;
        this.isConnected = true;

        if (!wasConnected) {
          this.executeAll();
        }
      } catch {
        this.isConnected = false;
      } finally {
        clearTimeout(timeout);
      }
    },

    register(id, callback, intervalSec) {
      const existing = this.tasks[id];

      if (existing) {
        clearInterval(existing.timerId);

        existing.callback = callback;
        existing.intervalSec = intervalSec;
        existing.timerId = setInterval(() => this.execute(existing), intervalSec * 1000);

        return;
      }

      const task = {
        callback,
        intervalSec,
        timerId: null,
        running: false,
      };

      task.timerId = setInterval(() => this.execute(task), intervalSec * 1000);

      this.tasks[id] = task;

      if (this.isConnected) {
        this.execute(task);
      }
    },

    unregister(id) {
      const task = this.tasks[id];

      if (!task) {
        return;
      }

      clearInterval(task.timerId);
      delete this.tasks[id];
    },

    async execute(task) {
      if (!this.isConnected || task.running) {
        return;
      }

      task.running = true;

      try {
        await task.callback();
      } finally {
        task.running = false;
      }
    },

    executeAll() {
      for (const task of Object.values(this.tasks)) {
        this.execute(task);
      }
    },
  });

  Alpine.store("settings", {
    settings: {},
    revision: 0,
    loading: false,

    async init() {
      if (document.body.classList.contains("page-login")) {
        return;
      }

      await this.loadSettings();
    },

    async loadSettings() {
      if (this.loading) {
        return;
      }

      this.loading = true;

      try {
        const res = await fetch("/api/settings/definition");

        if (!res.ok) {
          throw new Error("Failed to load settings");
        }

        this.settings = await res.json();
      } finally {
        this.revision++;
        this.loading = false;
      }
    },

    getByGroup(group) {
      const settings = {};

      if (!(group in this.settings)) {
        return null;
      }

      for (const [id, setting] of Object.entries(this.settings[group])) {
        settings[id] = { id, ...setting };
      }

      return settings;
    },

    getListByGroup(group) {
      return Object.values(this.getByGroup(group));
    },

    getById(group, id) {
      const settings = this.getByGroup(group);

      if (settings === null || !(id in settings)) {
        return null;
      }

      return settings[id];
    },

    async update(group, id, value) {
      try {
        const res = await fetch("/api/settings", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            key: `${group}.${id}`,
            value: value,
          }),
        });

        const result = await res.json();

        if (!res.ok) {
          return {
            success: false,
            message: result.message ?? "設定の更新に失敗しました",
          };
        }

        this._set(group, id, result.value);

        return {
          success: true,
          value: result.value,
        };
      } catch {
        return {
          success: false,
          message: "サーバーに接続できませんでした",
        };
      }
    },

    _set(group, id, value) {
      if (!(group in this.settings)) {
        return;
      }

      if (!(id in this.settings[group])) {
        return;
      }

      this.settings[group][id].value = value;
      this.revision++;
    },
  });

  Alpine.store("temperatureAlert", {
    alerting: false,
    detected: null,
    message: "温度",

    updateTemperatureAlert(tempAlert) {
      this.alerting = tempAlert.alerting;
      this.detected = tempAlert.type;

      if (this.detected === null) {
        this.message = "温度";
      } else {
        const status = this.detected == "high" ? "高温" : "低温";
        const detectedMs = Date.parse(tempAlert.since);
        const elapsedSec = (Date.now() - detectedMs) / 1000;

        if (elapsedSec <= 60) {
          this.message = `${status} - ${Math.floor(elapsedSec)}秒経過`;
        } else {
          this.message = `${status} - ${Math.floor(elapsedSec / 60)}分経過`;
        }
      }
    },
  });

  Alpine.data("body", () => ({
    formatDateObject(date, format) {
      const values = {
        YYYY: String(date.getFullYear()).padStart(4, "0"),
        YY: String(date.getFullYear()).slice(-2),
        MM: String(date.getMonth() + 1).padStart(2, "0"),
        DD: String(date.getDate()).padStart(2, "0"),
        HH: String(date.getHours()).padStart(2, "0"),
        mm: String(date.getMinutes()).padStart(2, "0"),
        ss: String(date.getSeconds()).padStart(2, "0"),
      };

      return format.replace(/YYYY|YY|MM|DD|HH|mm|ss/g, (match) => values[match]);
    },

    formatDate(date, format = "YYYY-MM-DD") {
      if (!date) {
        return "";
      }

      if (date instanceof Date) {
        return this.formatDateObject(date, format);
      }

      if (typeof date === "string") {
        return this.formatDateObject(new Date(date), format);
      }

      throw new TypeError("date must be a Date or ISO date string");
    },
  }));

  Alpine.data("navigation", () => ({
    sidebarOpen: false,

    init() {
      this.closeSidebarOnDesktop();
    },

    closeSidebarOnDesktop() {
      const media = window.matchMedia("(min-width: 1025px)");

      const handler = (e) => {
        if (e.matches) this.sidebarOpen = false;
      };

      media.addEventListener("change", handler);
    },
  }));

  Alpine.data("theme", () => ({
    theme: localStorage.getItem(THEME_STORAGE_KEY) ?? "system",

    init() {
      this.applyTheme();
    },

    setSystemTheme() {
      this.setTheme("system");
    },

    setLightTheme() {
      this.setTheme("light");
    },

    setDarkTheme() {
      this.setTheme("dark");
    },

    setTheme(theme) {
      this.theme = theme;
      this.applyTheme();
    },

    applyTheme() {
      document.documentElement.dataset.theme = this.theme;
      localStorage.setItem(THEME_STORAGE_KEY, this.theme);
    },
  }));
});
