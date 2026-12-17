document.addEventListener("alpine:init", () => {
  Alpine.data("plantImage", () => ({
    reconnectDelayMS: 2000,
    streamStallTimeoutMS: 12000,
    currentObjectURL: null,

    init() {
      this.runStream();
    },

    async runStream() {
      while (true) {
        try {
          await this.readStream();
        } catch {}

        await new Promise((resolve) => setTimeout(resolve, this.reconnectDelayMS));
      }
    },

    async readStream() {
      const res = await fetch(`/api/stream?t=${Date.now()}`, {
        cache: "no-store",
      });
      if (!res.ok || !res.body) {
        throw new Error(`HTTP ${res.status}`);
      }

      const reader = res.body.getReader();
      let buffer = new Uint8Array(0);

      try {
        while (true) {
          const { done, value } = await this.readWithTimeout(reader);

          if (done) {
            return;
          }

          buffer = this.appendBuffer(buffer, value);

          let jpeg;
          while ((jpeg = this.takeFrame(buffer)) !== null) {
            buffer = jpeg.rest;
            this.showFrame(jpeg.data);
          }
        }
      } finally {
        reader.cancel().catch(() => {});
      }
    },

    readWithTimeout(reader) {
      let timer;

      const timeout = new Promise((_, reject) => {
        timer = setTimeout(() => reject(new Error("stream stalled")), this.streamStallTimeoutMS);
      });

      return Promise.race([reader.read(), timeout]).finally(() => clearTimeout(timer));
    },

    appendBuffer(buffer, value) {
      if (buffer.length === 0) {
        return value;
      }

      const merged = new Uint8Array(buffer.length + value.length);
      merged.set(buffer);
      merged.set(value, buffer.length);

      return merged;
    },

    // multipartの1フレーム分が揃っていればJPEGを取り出す。不足ならnull
    takeFrame(buffer) {
      const headerEnd = this.indexOfHeaderEnd(buffer);

      if (headerEnd === -1) {
        return null;
      }

      const header = new TextDecoder().decode(buffer.subarray(0, headerEnd));
      const match = header.match(/Content-Length:\s*(\d+)/i);

      if (!match) {
        return { data: null, rest: buffer.subarray(headerEnd + 4) };
      }

      const frameStart = headerEnd + 4;
      const frameEnd = frameStart + Number(match[1]);

      if (buffer.length < frameEnd) {
        return null;
      }

      return {
        data: buffer.subarray(frameStart, frameEnd),
        rest: buffer.subarray(frameEnd),
      };
    },

    indexOfHeaderEnd(buffer) {
      for (let i = 0; i + 3 < buffer.length; i++) {
        if (buffer[i] === 0x0d && buffer[i + 1] === 0x0a && buffer[i + 2] === 0x0d && buffer[i + 3] === 0x0a) {
          return i;
        }
      }

      return -1;
    },

    showFrame(jpeg) {
      if (!jpeg) {
        return;
      }

      const url = URL.createObjectURL(new Blob([jpeg], { type: "image/jpeg" }));
      const previous = this.currentObjectURL;

      this.currentObjectURL = url;
      this.$refs.img.src = url;

      if (previous) {
        URL.revokeObjectURL(previous);
      }
    },

    async saveImage() {
      const res = await fetch("/api/image", { cache: "no-store" });

      if (!res.ok) {
        return;
      }

      const blob = await res.blob();

      if (!blob) {
        return;
      }

      const url = URL.createObjectURL(blob);
      const capturedAt = new Date(res.headers.get("MizuMori-Captured-At"));

      const a = document.createElement("a");
      a.href = url;
      a.download = `MizuMori_${this.formatDate(capturedAt, "YYYYMMDDHHmmss")}.jpg`;
      a.click();
      a.remove();

      URL.revokeObjectURL(url);
    },
  }));

  Alpine.data("sensorValues", () => ({
    soilMoisture: null,
    temperature: null,
    humidity: null,
    measuredAt: null,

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
      this.temperature = sensorValues.temperature.value.toFixed(1);
      this.humidity = sensorValues.humidity.value.toFixed(1);

      this.$store.temperatureAlert.updateTemperatureAlert(sensorValues.temperature.alert);
    },
  }));

  Alpine.data("systemStatus", () => ({}));

  Alpine.data("systemHistory", () => ({
    WATERING_HISTORY_FETCH_INTERVAL_SEC: 10,

    WATERING_TYPE: {
      auto: "自動",
      manual: "手動",
    },

    histories: [],
    total: 0,
    showCount: 10,

    init() {
      const historyList = this.$refs.historyList;
      const listHeight = historyList.clientHeight;
      const itemHeight = parseFloat(getComputedStyle(historyList).getPropertyValue("--history-item-height"));
      const gap = parseFloat(getComputedStyle(historyList).rowGap) || 0;

      this.showCount = Math.max(6, parseInt(listHeight / (gap + itemHeight)) + 1);

      this.$store.polling.register(
        "wateringHistory",
        () => {
          if (this.histories.length === 0) {
            this.getWateringHistory();
          } else {
            this.getNewWateringHistory();
          }
        },
        this.WATERING_HISTORY_FETCH_INTERVAL_SEC,
      );
    },

    async getWateringHistory() {
      const before_id = this.histories.length > 0 ? Math.min(...this.histories.map((history) => history.id)) : null;
      const limit = this.showCount - this.histories.length;

      if (limit <= 0) {
        return;
      }

      const res = await fetch(`/api/watering-history?before_id=${before_id}&limit=${limit}`);

      if (!res.ok) {
        throw new Error(`HTTP ${res.status}`);
      }

      const { histories, total_count } = await res.json();

      this.histories.push(...histories);
      this.total = total_count;
    },

    async getNewWateringHistory() {
      const max_id = this.histories.length > 0 ? Math.max(...this.histories.map((history) => history.id)) : null;

      if (max_id === null) {
        return;
      }

      const res = await fetch(`/api/watering-history?after_id=${max_id}`);

      if (!res.ok) {
        throw new Error(`HTTP ${res.status}`);
      }

      const { histories, total_count } = await res.json();

      this.histories.unshift(...histories);
      this.showCount += histories.length;
      this.total = total_count;
    },

    showMoreHistory() {
      this.showCount += 10;
      this.getWateringHistory();
    },
  }));

  Alpine.data("sensorCharts", () => ({
    chart: null,

    async init() {
      Chart.defaults.font.family = '"IBM Plex Sans JP", sans-serif';
      Chart.defaults.font.size = 12;

      this.chart = new Chart(this.$refs.chart, {
        type: "line",
        data: {
          labels: Array.from({ length: 64 }, (_, i) => {
            const date = new Date(2026, 9, 18, 0, 0);
            date.setHours(date.getHours() + i * 1.5);
            return `${date.getMonth() + 1}/${String(date.getDate()).padStart(2, "0")} ${String(date.getHours()).padStart(2, "0")}:${String(date.getMinutes()).padStart(2, "0")}`;
          }),
          datasets: [
            {
              label: "土壌水分 (%)",
              data: [
                65,
                64,
                66,
                63,
                61,
                64,
                62,
                60,
                61,
                58,
                57,
                59,
                56,
                54,
                57,
                55,
                53,
                54,
                51,
                52,
                50,
                48,
                51,
                49,
                47,
                46,
                48,
                45,
                44,
                46,
                null,
                null,
                null,
                null,
                null,
                43,
                45,
                42,
                41,
                43,
                40,
                42,
                39,
                41,
                38,
                37,
                39,
                36,
                35,
                37,
                34,
                36,
                33,
                32,
                34,
                31,
                30,
                32,
                29,
                28,
                30,
                27,
                26,
                28,
                25,
              ],
              borderColor: "#10a37f",
              tension: 0.2,
              spanGaps: false,
            },
          ],
        },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          elements: {
            point: {
              radius: 0,
            },
          },
          scales: {
            x: {
              ticks: {
                stepSize: 20,
              },
            },
            y: {
              min: 0,
              max: 100,
              ticks: {
                stepSize: 20,
              },
            },
          },
        },
      });
    },
  }));
});
