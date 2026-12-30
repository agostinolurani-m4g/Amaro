import "uplot/dist/uPlot.min.css";
import uPlot from "uplot";
import { useEffect, useRef, useState } from "react";
import type { Telemetry } from "../types";
import { chartTheme } from "../lib/chartTheme";
import { useTheme } from "../lib/theme";

interface PowerChartProps {
  telemetry: Telemetry | null;
  targetPower?: number;
}

const WINDOW_SECS = 300;

type ChartWindow = "rolling" | "full";

/**
 * Scala sempre valida, anche senza dati: con una scala vuota uPlot va in errore
 * al primo disegno e da lì in poi il grafico resta bianco.
 */
function fixedFloorRange(minTop: number) {
  return (_u: uPlot, _min: number | null, max: number | null): uPlot.Range.MinMax => [
    0,
    Math.max(minTop, Math.ceil((max ?? 0) * 1.1)),
  ];
}

interface SeriesToggle {
  power: boolean;
  target: boolean;
  cadence: boolean;
  hr: boolean;
}

export function PowerChart({
  telemetry,
  targetPower,
}: PowerChartProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const plotRef = useRef<uPlot | null>(null);
  const dataRef = useRef({
    t: [] as number[],
    power: [] as (number | null)[],
    target: [] as (number | null)[],
    cadence: [] as (number | null)[],
    hr: [] as (number | null)[],
  });
  const startRef = useRef<number | null>(null);
  const [windowMode, setWindowMode] = useState<ChartWindow>("rolling");
  const windowRef = useRef(windowMode);
  const [series, setSeries] = useState<SeriesToggle>({
    power: true,
    target: true,
    cadence: true,
    hr: true,
  });
  windowRef.current = windowMode;
  const theme = useTheme();
  const seriesRef = useRef(series);
  seriesRef.current = series;

  useEffect(() => {
    const container = containerRef.current;
    if (!container) return;

    const build = () => {
      if (plotRef.current) return;
      const width = container.clientWidth;
      if (width <= 0) return;

      const opts: uPlot.Options = {
        width,
        height: 280,
      series: [
        {
          label: "Tempo",
          value: (_u, v) => (v == null ? "—" : `${Math.floor(v / 60)}:${String(Math.floor(v % 60)).padStart(2, "0")}`),
        },
        {
          label: "Potenza",
          stroke: chartTheme.power,
          width: chartTheme.width.main,
          fill: chartTheme.powerFill,
        },
        {
          label: "Target",
          stroke: chartTheme.target,
          width: chartTheme.width.secondary,
          dash: [6, 4],
        },
        {
          label: "Cadenza",
          stroke: chartTheme.cadence,
          width: chartTheme.width.secondary,
          scale: "cadence",
        },
        { label: "FC", stroke: chartTheme.hr, width: chartTheme.width.secondary, scale: "hr" },
      ],
      axes: [
        {
          stroke: chartTheme.axis,
          grid: { stroke: chartTheme.grid },
          values: (_u, ticks) =>
            ticks.map((v) => {
              const m = Math.floor(v / 60);
              const s = Math.floor(v % 60);
              return `${m}:${s.toString().padStart(2, "0")}`;
            }),
        },
        {
          stroke: chartTheme.axis,
          grid: { stroke: chartTheme.grid },
          label: "W",
        },
        {
          scale: "cadence",
          side: 1,
          stroke: chartTheme.cadence,
          grid: { show: false },
          label: "rpm",
        },
        {
          scale: "hr",
          side: 1,
          stroke: chartTheme.hr,
          grid: { show: false },
          label: "bpm",
        },
      ],
      scales: {
        x: {
          time: false,
          range: () => {
            const t = dataRef.current.t;
            const last = t.length > 0 ? t[t.length - 1] : 0;
            return windowRef.current === "rolling"
              ? [Math.max(0, last - WINDOW_SECS), Math.max(WINDOW_SECS, last)]
              : [0, Math.max(60, last)];
          },
        },
        y: { range: fixedFloorRange(100) },
        cadence: { range: fixedFloorRange(120) },
        hr: { range: fixedFloorRange(200) },
      },
      legend: { show: true },
    };

    plotRef.current = new uPlot(opts, [[], [], [], [], []], container);
    const shown = seriesRef.current;
    [shown.power, shown.target, shown.cadence, shown.hr].forEach((show, i) => plotRef.current?.setSeries(i + 1, { show }));
    if (dataRef.current.t.length > 0) {
      plotRef.current.setData([
        dataRef.current.t,
        dataRef.current.power,
        dataRef.current.target,
        dataRef.current.cadence,
        dataRef.current.hr,
      ]);
    }
    };

    build();

    const ro = new ResizeObserver(() => {
      if (!plotRef.current) {
        build();
        return;
      }
      const width = container.clientWidth;
      if (width > 0) {
        plotRef.current.setSize({ width, height: 280 });
      }
    });
    ro.observe(container);

    return () => {
      ro.disconnect();
      plotRef.current?.destroy();
      plotRef.current = null;
    };
  }, [theme]);

  useEffect(() => {
    if (!plotRef.current) return;
    plotRef.current.setSeries(1, { show: series.power });
    plotRef.current.setSeries(2, { show: series.target });
    plotRef.current.setSeries(3, { show: series.cadence });
    plotRef.current.setSeries(4, { show: series.hr });
  }, [series]);

  useEffect(() => {
    if (!telemetry || !plotRef.current) return;

    if (startRef.current === null) {
      startRef.current = telemetry.timestampMs;
    }

    const elapsed = (telemetry.timestampMs - startRef.current) / 1000;
    const power = telemetry.power ?? null;
    const target = targetPower ?? telemetry.targetPower ?? null;
    const cadence = telemetry.cadence ?? null;
    const hr = telemetry.heartRate ?? null;

    dataRef.current.t.push(elapsed);
    dataRef.current.power.push(power);
    dataRef.current.target.push(target);
    dataRef.current.cadence.push(cadence);
    dataRef.current.hr.push(hr);

    // I dati si tengono tutti: la finestra visibile la decide la scala x.
    plotRef.current.setData([
      dataRef.current.t,
      dataRef.current.power,
      dataRef.current.target,
      dataRef.current.cadence,
      dataRef.current.hr,
    ]);
  }, [telemetry, targetPower, windowMode]);

  return (
    <div className="card live-chart">
      <div className="live-chart__bar">
        <div className="seg" role="group" aria-label="Finestra del grafico">
          <button type="button" aria-pressed={windowMode === "rolling"} onClick={() => setWindowMode("rolling")}>
            Ultimi 5 min
          </button>
          <button type="button" aria-pressed={windowMode === "full"} onClick={() => setWindowMode("full")}>
            Tutta la sessione
          </button>
        </div>
        <div className="chip-row" role="group" aria-label="Serie del grafico">
          {(
            [
              ["power", "Potenza"],
              ["target", "Target"],
              ["cadence", "Cadenza"],
              ["hr", "FC"],
            ] as const
          ).map(([key, label]) => (
            <button
              key={key}
              type="button"
              className={`chip live-serie live-serie--${key}${series[key] ? "" : " live-serie--off"}`}
              aria-pressed={series[key]}
              onClick={() => setSeries((prev) => ({ ...prev, [key]: !prev[key] }))}
            >
              {label}
            </button>
          ))}
        </div>
      </div>
      <div className="power-chart" ref={containerRef} />
    </div>
  );
}
