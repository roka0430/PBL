document.addEventListener("alpine:init", () => {
  Alpine.store("watering", {
    syncAfterEmergencyStop: null,
  });

  Alpine.store("popup", {
    opened: false,
    id: "",

    settingGroup: null,
    settingId: null,
    revision: 0,

    open(id, settingGroup, settingId) {
      this.id = id;
      this.settingGroup = settingGroup;
      this.settingId = settingId;
      this.opened = true;
      this.revision++;
    },

    close() {
      this.id = "";
      this.opened = false;
    },
  });

  Alpine.data("sensors", () => ({
    soilMoisture: null,
    soilMoistureRaw: null,
    temperature: null,
    humidity: null,
    measuredAt: null,

    tempAlert: {
      alerting: false,
      detected: null,
      message: "温度",
    },

    init() {
      this.$watch(
        () => this.$store.settings.revision,
        () => {
          const sensingIntervalSec = this.$store.settings.getById("sys", "sensing_interval_sec");
          this.$store.polling.register("sensorValues", () => this.updateSensorValues(), sensingIntervalSec.value);
        },
      );
    },

    async updateSensorValues() {
      const res = await fetch("/api/sensors", {
        cache: "no-store",
      });

      if (!res.ok) {
        throw new Error(`HTTP ${res.status}`);
      }

      const sensorValues = await res.json();

      if (!sensorValues.ready) {
        console.log("Sensors are not ready yet.");
        return;
      }

      const measuredAts = Object.values(sensorValues)
        .map((value) => value.measured_at)
        .filter(Boolean);
      this.measuredAt = new Date(Math.min(...measuredAts.map((date) => new Date(date).getTime())));

      this.soilMoisture = sensorValues.soil_moisture.value.toFixed(1);
      this.soilMoistureRaw = sensorValues.soil_moisture_raw.value.toFixed(0);
      this.temperature = sensorValues.temperature.value.toFixed(1);
      this.humidity = sensorValues.humidity.value.toFixed(1);

      this.updateTemperatureAlert(sensorValues.temperature.alert);
    },

    updateTemperatureAlert(tempAlert) {
      this.tempAlert.alerting = tempAlert.alerting;
      this.tempAlert.detected = tempAlert.type;

      if (this.tempAlert.detected === null) {
        this.tempAlert.message = "温度";
      } else {
        const status = this.tempAlert.detected == "high" ? "高温" : "低温";
        const detectedMs = Date.parse(tempAlert.since);
        const elapsedSec = (Date.now() - detectedMs) / 1000;

        if (elapsedSec <= 60) {
          this.tempAlert.message = `${status} - ${Math.floor(elapsedSec)}秒経過`;
        } else {
          this.tempAlert.message = `${status} - ${Math.floor(elapsedSec / 60)}分経過`;
        }
      }
    },
  }));

  Alpine.data("emergencyStop", () => ({
    stopping: false,

    async emergencyStop() {
      this.stopping = true;

      try {
        const res = await fetch("/api/watering/emergency-stop", { method: "POST" });

        if (!res.ok) {
          throw new Error("緊急停止に失敗しました");
        }

        await this.$store.watering.syncAfterEmergencyStop?.();

        alert("緊急停止しました");
      } finally {
        this.stopping = false;
      }
    },
  }));

  Alpine.data("autoWatering", () => ({
    MODES: {
      OFF: "off",
      THRESHOLD_CONTROL: "threshold_control",
      FIXED_AMOUNT: "fixed_amount",
      SCHEDULED: "scheduled",
    },

    changeModeDelayMS: 1000,

    settings: [],
    mode: null,
    enable: false,
    updating: true,
    canChangeMode: true,

    async init() {
      await this.syncWateringMode();
      this.loadSettings();

      this.$store.watering.syncAfterEmergencyStop = () => this.onEmergencyStop();

      this.$watch(
        () => this.$store.settings.revision,
        () => {
          this.loadSettings();
        },
      );
    },

    get group() {
      return this.mode.slice(0, 3);
    },

    async onEmergencyStop() {
      this.enable = false;
      this.updating = true;

      try {
        await this.syncWateringMode();
        this.loadSettings();
      } finally {
        this.updating = false;
      }
    },

    async syncWateringMode() {
      const res = await fetch("/api/auto-watering-mode");

      if (!res.ok) {
        throw new Error("Failed to load current watering mode");
      }

      const { mode } = await res.json();

      if (mode === this.MODES.OFF) {
        this.mode = this.MODES.THRESHOLD_CONTROL;
        this.enable = false;
        this.updating = false;
        return;
      }

      if (Object.values(this.MODES).includes(mode)) {
        this.mode = mode;
        this.enable = true;
      }

      this.updating = false;
    },

    loadSettings() {
      this.settings = this.$store.settings.getListByGroup(this.group);
    },

    toggleMode() {
      if (!this.canChangeMode) {
        return;
      }

      if (!confirm(`自動給水を${this.enable ? "無効" : "有効"}化しますか？`)) {
        return;
      }

      this.canChangeMode = false;

      this.enable = !this.enable;
      this.syncMode();

      setTimeout(() => {
        this.canChangeMode = true;
      }, this.changeModeDelayMS);
    },

    async changeMode() {
      this.canChangeMode = false;

      if (this.enable) {
        await this.syncMode();
      } else {
        this.loadSettings();
      }

      setTimeout(() => {
        this.canChangeMode = true;
      }, this.changeModeDelayMS);
    },

    async syncMode() {
      console.log(this.getCurrentMode);

      this.updating = true;

      const res = await fetch("/api/auto-watering-mode", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ mode: this.getCurrentMode }),
      });

      if (!res.ok) {
        throw new Error("モードを変更できませんでした");
      }

      this.updating = false;
      this.loadSettings();
    },

    get getCurrentMode() {
      if (!this.enable) {
        return this.MODES.OFF;
      }

      return this.mode;
    },
  }));

  Alpine.data("manualWatering", () => ({
    amount: 10,
    watering: true,
    timeout: null,

    init() {
      this.watchSystem();
    },

    async startWatering() {
      if (!confirm("給水しますか？")) {
        return;
      }

      const amount = this.amount;
      this.amount = 10;

      const res = await fetch("/api/watering", {
        method: "POST",
        headers: { "Content-Type": "application/x-www-form-urlencoded" },
        body: new URLSearchParams({
          amount: amount,
        }),
      });

      const result = await res.json();

      if (result.success) {
        this.watering = true;
        this.watchSystem();
      } else {
        console.log(result);
        alert("給水に失敗しました。");
      }
    },

    stopWatering() {
      this.watering = false;
      clearTimeout(this.timeout);
      fetch("/api/watering/stop", { method: "POST" });
    },

    async watchSystem() {
      const res = await fetch("/api/status");

      if (res.ok) {
        const status = await res.json();
        if (status.status !== "watering") {
          this.watering = false;
          clearTimeout(this.timeout);
          return;
        }
      }

      this.timeout = setTimeout(() => this.watchSystem(), 1000);
    },
  }));

  Alpine.data("settings", () => ({
    settings: {},
    settingsLayout: [],

    SETTINGS_GROUPS: [
      {
        title: "温度警報",
        ids: [
          "high_temperature_threshold",
          "low_temperature_threshold",
          "temperature_alert_delay_sec",
          "temperature_alert_to_line",
        ],
      },
      {
        title: "センサ",
        ids: ["sensing_interval_sec", "soil_moisture_dry", "soil_moisture_wet"],
      },
      {
        title: "ポンプ",
        ids: ["pump_flow_rate_ml_sec", "pump_duty_cycle_percent"],
      },
      {
        title: "カメラ",
        ids: ["camera_stream_width", "camera_stream_fps", "camera_stream_jpeg_quality"],
      },
      {
        title: "システム",
        ids: ["save_sensor_history", "sensor_saving_interval_sec", "save_watering_history", "startup_waiting_sec"],
      },
    ],

    CALIBRATABLE_SETTINGS: ["soil_moisture_dry", "soil_moisture_wet", "pump_flow_rate_ml_sec"],

    init() {
      this.$watch(
        () => this.$store.settings.revision,
        () => {
          const settings = this.$store.settings.getByGroup("sys");
          this.settingsLayout = this.createSettingsLayout(settings);
        },
      );
    },

    createSettingsLayout(settings) {
      const settingsLayout = [];

      for (const { title, ids } of this.SETTINGS_GROUPS) {
        settingsLayout.push({
          type: "heading",
          label: title,
        });

        for (const id of ids) {
          settingsLayout.push(settings[id]);
        }
      }

      return settingsLayout;
    },

    isCalibratable(id) {
      return this.CALIBRATABLE_SETTINGS.includes(id);
    },
  }));

  Alpine.data("numberSettingsPopup", () => ({
    saving: false,

    group: null,
    id: null,

    description: null,
    heading: null,
    unit: null,
    min: null,
    max: null,
    defaultValue: null,
    currentValue: null,
    value: null,

    init() {
      this.$watch(
        () => this.$store.popup.revision,
        () => this.updatePopup(),
      );
    },

    updatePopup() {
      this.group = this.$store.popup.settingGroup;
      this.id = this.$store.popup.settingId;

      const setting = this.$store.settings.getById(this.group, this.id);

      this.description = setting.description;
      this.heading = setting.label;
      this.unit = setting.unit;
      this.min = setting.min;
      this.max = setting.max;
      this.defaultValue = setting.default;
      this.currentValue = this.value = setting.value;

      this.$nextTick(() => {
        this.$refs.input.focus();
      });
    },

    async save() {
      this.saving = true;

      const result = await this.$store.settings.update(this.group, this.id, Number(this.value));

      if (!result.success) {
        alert("設定値を変更できませんでした");
      }

      this.$store.popup.close();
      this.saving = false;
    },

    get validation() {
      const value = this.value;

      if (value === "") {
        return {
          isValid: false,
          message: "値を入力してください",
        };
      }

      const number = Number(value);

      if (!Number.isFinite(number)) {
        return {
          isValid: false,
          message: "数値を入力してください",
        };
      }

      if (this.min !== null && number < this.min) {
        return {
          isValid: false,
          message: `${this.min}${this.unit}以上の値を入力してください`,
        };
      }

      if (this.max !== null && number > this.max) {
        return {
          isValid: false,
          message: `${this.max}${this.unit}以下の値を入力してください`,
        };
      }

      return {
        isValid: true,
        message: "",
      };
    },
  }));

  Alpine.data("booleanSettingsPopup", () => ({
    saving: false,

    group: null,
    id: null,

    description: null,
    heading: null,
    defaultValue: null,
    currentValue: null,

    init() {
      this.$watch(
        () => this.$store.popup.revision,
        () => this.updatePopup(),
      );
    },

    updatePopup() {
      this.group = this.$store.popup.settingGroup;
      this.id = this.$store.popup.settingId;

      const setting = this.$store.settings.getById(this.group, this.id);

      this.description = setting.description;
      this.heading = setting.label;
      this.defaultValue = setting.default;
      this.currentValue = setting.value;
    },

    async save() {
      this.saving = true;

      const result = await this.$store.settings.update(this.group, this.id, !this.currentValue);

      if (!result.success) {
        alert("設定値を変更できませんでした");
      }

      this.$store.popup.close();
      this.saving = false;
    },
  }));

  Alpine.data("calibrationPopup", () => ({
    settingId: null,
    heading: null,
    description: null,
    unit: null,
    min: null,
    max: null,
    defaultValue: null,
    currentValue: null,
    value: null,

    calibrationStatus: "idle",
    calibrating: false,
    complete: false,
    saving: false,

    init() {
      this.$watch(
        () => this.$store.popup.revision,
        () => this.updatePopup(),
      );
    },

    updatePopup() {
      this.group = this.$store.popup.settingGroup;
      this.id = this.$store.popup.settingId;
      const setting = this.$store.settings.getById(this.group, this.id);

      this.settingId = `${this.group}.${this.id}`;
      this.description = setting.description;
      this.heading = setting.label;
      this.unit = setting.unit;
      this.min = setting.min;
      this.max = setting.max;
      this.defaultValue = setting.default;
      this.currentValue = setting.value;
      this.value = null;
      this.calibrationStatus = "idle";

      this.calibrating = false;
      this.complete = false;
    },

    async save() {
      if (!this.validation) {
        return;
      }

      this.saving = true;
      const result = await this.$store.settings.update(this.group, this.id, Number(this.value));

      if (!result.success) {
        alert("設定値を変更できませんでした");
      }

      this.$store.popup.close();
      this.saving = false;
    },

    get validation() {
      const value = this.value;

      if (value != 0 && value == null) {
        return false;
      }

      const number = Number(value);

      if (!Number.isFinite(number)) {
        return false;
      }

      if (this.min !== null && number < this.min) {
        return false;
      }

      if (this.max !== null && number > this.max) {
        return false;
      }

      return true;
    },

    async drySoilCalibrate() {
      if (!confirm("測定を開始しますか？")) {
        return;
      }

      this.value = null;
      this.calibrating = true;
      this.calibrationStatus = "measuring";

      const res = await fetch("/api/calibration/soil-moisture-dry", {
        method: "POST",
      });

      if (!res.ok) {
        this.calibrating = false;
        this.calibrationStatus = "error";
        return;
      }

      const result = await res.json();

      this.calibrating = false;
      this.complete = true;
      this.value = result.value;
      this.calibrationStatus = "success";
    },

    async wetSoilCalibrate() {
      if (!confirm("測定を開始しますか？")) {
        return;
      }

      this.value = null;
      this.calibrating = true;
      this.calibrationStatus = "measuring";

      const res = await fetch("/api/calibration/soil-moisture-wet", {
        method: "POST",
      });

      if (!res.ok) {
        this.calibrating = false;
        this.calibrationStatus = "error";
        return;
      }

      const result = await res.json();

      this.calibrating = false;
      this.complete = true;
      this.value = result.value;
      this.calibrationStatus = "success";
    },

    async pumpFlowRateCalibrate(durationSec) {
      if (!confirm(`${durationSec}秒給水を開始しますか？`)) {
        return;
      }

      this.value = null;
      this.calibrating = true;
      this.calibrationStatus = "measuring";

      const res = await fetch("/api/calibration/pump-flow-rate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ duration_sec: durationSec }),
      });

      if (!res.ok) {
        this.calibrating = false;
        this.calibrationStatus = "error";
        return;
      }

      const result = await res.json();

      this.calibrating = false;
      this.value = result.value;
      this.calibrationStatus = "success";
    },

    async pumpFlowRateCalibrateStop() {
      await fetch("/api/watering/stop", { method: "POST" });
    },
  }));

  Alpine.data("calibrationPumpFlowRatePopup", () => ({
    v1: 0,
    v2: 0,
    v3: 0,
    v4: 0,

    init() {
      this.$watch(
        () => this.pumpFlowRate,
        (rate) => {
          this.value = rate;
        },
      );

      this.$watch(
        () => this.$store.popup.revision,
        () => this.updatePopup(),
      );
    },

    get pumpFlowRate() {
      const [v1, v2, v3, v4] = [this.v1, this.v2, this.v3, this.v4].map(Number);
      const rate = (v1 + v2 + v3 + v4) / 40;
      return Math.round(rate * 100) / 100;
    },

    updatePopup() {
      this.v1 = 0;
      this.v2 = 0;
      this.v3 = 0;
      this.v4 = 0;
    },
  }));
});
