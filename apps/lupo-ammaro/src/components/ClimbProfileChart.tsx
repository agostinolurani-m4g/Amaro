import "uplot/dist/uPlot.min.css";
import uPlot from "uplot";
import { useEffect, useMemo, useRef } from "react";
import { wattsForClimb } from "../lib/climbPhysics";
import { chartPoints, type ClimbProfile } from "../lib/climbProfiles";
import { chartTheme } from "../lib/chartTheme";
import { useTheme } from "../lib/theme";

interface ClimbProfileChartProps {
  profile: ClimbProfile;
  riderKg: number;
  height?: number;
  distanceM?: number;
}

export function ClimbProfileChart({
  profile,
  riderKg,
  height = 220,
  distanceM,
}: ClimbProfileChartProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const plotRef = useRef<uPlot | null>(null);
  const distanceRef = useRef(distanceM);
  distanceRef.current = distanceM;
  const theme = useTheme();

  const data = useMemo(() => {
    const samples = chartPoints(profile, 20);
    const watts = samples.map((s) => wattsForClimb(riderKg, s.gradePercent));
    return {
      x: samples.map((s) => s.distanceM / 1000),
      elev: samples.map((s) => s.elevationM),
      grade: samples.map((s) => s.gradePercent),
      // Media mobile su ~400 m, solo per la lettura: campione per campione la linea è illeggibile.
      watts: watts.map((_, i) => {
        const near = watts.slice(Math.max(0, i - 10), i + 11);
        return Math.round(near.reduce((sum, w) => sum + w, 0) / near.length);
      }),
    };
  }, [profile, riderKg]);

  useEffect(() => {
    const container = containerRef.current;
    if (!container) return;

    const build = () => {
      const width = container.clientWidth;
      if (width <= 0) return;
      plotRef.current?.destroy();

      const elevMax = Math.max(...data.elev) + 40;
      const elevMin = Math.min(...data.elev) - 20;
      const wattMax = Math.max(...data.watts) * 1.12;

      const opts: uPlot.Options = {
        width,
        height,
        series: [
          { label: "km", value: (_u, v) => (v == null ? "--" : v.toFixed(1)) },
          {
            label: "Quota",
            stroke: chartTheme.elevation,
            width: chartTheme.width.main,
            fill: chartTheme.elevationFill,
            scale: "elev",
            points: { show: false },
          },
          {
            label: "Stima W",
            stroke: chartTheme.power,
            width: chartTheme.width.main,
            scale: "w",
            points: { show: false },
          },
        ],
        axes: [
          {
            stroke: chartTheme.axis,
            grid: { stroke: chartTheme.grid },
            values: (_u, ticks) => ticks.map((t) => `${t.toFixed(1)} km`),
          },
          {
            scale: "elev",
            stroke: chartTheme.elevation,
            grid: { stroke: chartTheme.grid },
            label: "m",
          },
          {
            scale: "w",
            side: 1,
            stroke: chartTheme.power,
            grid: { show: false },
            label: "W",
          },
        ],
        scales: {
          // `range` e non `min`/`max`: con questi uPlot non disegnava né asse x né serie.
          x: { time: false, range: [0, profile.lengthM / 1000] },
          elev: { range: [elevMin, elevMax] },
          w: { range: [0, wattMax] },
        },
        legend: { show: true },
        hooks: {
          draw: [
            (u) => {
              const d = distanceRef.current;
              if (d == null) return;
              const x = u.valToPos(d / 1000, "x", true);
              const ctx = u.ctx;
              ctx.save();
              ctx.strokeStyle = chartTheme.power;
              ctx.setLineDash([4, 4]);
              ctx.beginPath();
              ctx.moveTo(x, u.bbox.top);
              ctx.lineTo(x, u.bbox.top + u.bbox.height);
              ctx.stroke();
              ctx.restore();
            },
          ],
        },
      };

      plotRef.current = new uPlot(opts, [data.x, data.elev, data.watts], container);
    };

    build();
    const ro = new ResizeObserver(() => {
      if (!plotRef.current) {
        build();
        return;
      }
      const width = container.clientWidth;
      if (width > 0) plotRef.current.setSize({ width, height });
    });
    ro.observe(container);
    return () => {
      ro.disconnect();
      plotRef.current?.destroy();
      plotRef.current = null;
    };
  }, [data, height, profile.lengthM, theme]);

  useEffect(() => {
    plotRef.current?.redraw();
  }, [distanceM]);

  return (
    <div
      className="workout-profile-chart"
      ref={containerRef}
      style={{ minHeight: height, width: "100%" }}
    />
  );
}
