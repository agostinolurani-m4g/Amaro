import "uplot/dist/uPlot.min.css";
import uPlot from "uplot";
import { useEffect, useMemo, useRef } from "react";
import type { SessionSeriesPoint } from "../types";
import { chartTheme } from "../lib/chartTheme";
import { useTheme } from "../lib/theme";

interface SessionSeriesChartProps {
  series: SessionSeriesPoint[];
  height?: number;
}

export function SessionSeriesChart({
  series,
  height = 260,
}: SessionSeriesChartProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const plotRef = useRef<uPlot | null>(null);
  const theme = useTheme();

  const data = useMemo(() => {
    const t = series.map((p) => p.t);
    const power = series.map((p) => p.power ?? null);
    const target = series.map((p) => p.target ?? null);
    const hr = series.map((p) => p.hr ?? null);
    const cadence = series.map((p) => p.cadence ?? null);
    return [t, power, target, hr, cadence] as uPlot.AlignedData;
  }, [series]);

  useEffect(() => {
    if (!containerRef.current || series.length === 0) return;

    // Sul telefono: niente titoli degli assi né terzo asse, che rubano spazio al grafico.
    const narrow = containerRef.current.clientWidth < 560;

    const opts: uPlot.Options = {
      width: containerRef.current.clientWidth,
      height,
      series: [
        {},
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
        { label: "FC", stroke: chartTheme.hr, width: chartTheme.width.secondary, scale: "hr" },
        {
          label: "Cadenza",
          stroke: chartTheme.cadence,
          width: chartTheme.width.secondary,
          scale: "cadence",
        },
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
          label: narrow ? undefined : "W",
          size: narrow ? 40 : 50,
        },
        {
          scale: "hr",
          side: 1,
          stroke: chartTheme.hr,
          grid: { show: false },
          label: narrow ? undefined : "bpm",
          size: narrow ? 36 : 50,
        },
        {
          scale: "cadence",
          show: !narrow,
          side: 1,
          stroke: chartTheme.cadence,
          grid: { show: false },
          label: "rpm",
        },
      ],
      scales: {
        x: { time: false },
        hr: { auto: true },
        cadence: { auto: true },
      },
      legend: { show: true },
    };

    plotRef.current = new uPlot(opts, data, containerRef.current);

    const onResize = () => {
      if (plotRef.current && containerRef.current) {
        plotRef.current.setSize({
          width: containerRef.current.clientWidth,
          height,
        });
      }
    };
    // Si adatta anche quando cambia la scheda, non solo la finestra.
    const observer = new ResizeObserver(onResize);
    observer.observe(containerRef.current);

    return () => {
      observer.disconnect();
      plotRef.current?.destroy();
      plotRef.current = null;
    };
  }, [height, series.length, theme]);

  useEffect(() => {
    if (!plotRef.current || series.length === 0) return;
    plotRef.current.setData(data);
  }, [data, series.length]);

  if (series.length === 0) {
    return null;
  }

  return <div className="session-series-chart" ref={containerRef} />;
}
