import { LineChart } from "echarts/charts";
import { GridComponent, LegendComponent, TooltipComponent } from "echarts/components";
import * as echarts from "echarts/core";
import { CanvasRenderer } from "echarts/renderers";
import { useEffect, useMemo, useRef } from "react";
import { fmtRp, type Musiman, type Tren } from "./api";

echarts.use([LineChart, GridComponent, TooltipComponent, LegendComponent, CanvasRenderer]);

const TINTA = "#1e2a22", REDAM = "#6b776e", GARIS = "#dfe4dc";
const AKTUAL = "#2f5d46", RAMALAN = "#c2603a";
const TAHUN = { 2024: "#9aa79a", 2025: "#5f7f6b", 2026: "#c2603a" } as Record<number, string>;
const dasar = {
  textStyle: { fontFamily: "Plus Jakarta Sans", color: REDAM },
  grid: { left: 8, right: 16, top: 36, bottom: 8, containLabel: true },
  tooltip: { trigger: "axis", backgroundColor: "#fff", borderColor: GARIS, textStyle: { color: TINTA } },
  legend: { top: 0, left: 0, icon: "roundRect", itemWidth: 12, itemHeight: 4, textStyle: { color: REDAM } },
};
const sumbuY = { type: "value", scale: true, splitLine: { lineStyle: { color: GARIS } },
                 axisLabel: { formatter: (v: number) => `${Math.round(v / 1000)}rb` } };

function useChart(opsi: echarts.EChartsCoreOption | null) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!ref.current || !opsi) return;
    const c = echarts.init(ref.current, undefined, { renderer: "canvas" });
    c.setOption(opsi);
    const ro = new ResizeObserver(() => c.resize());
    ro.observe(ref.current);
    return () => { ro.disconnect(); c.dispose(); };
  }, [opsi]);
  return ref;
}

export function GrafikTren({ data, tinggi = 340 }: { data: Tren | null; tinggi?: number }) {
  const opsi = useMemo(() => data && (() => {
    const tgl = [...data.aktual.map((d) => d.tanggal), ...data.ramalan.map((d) => d.tanggal)].map((t) => t.slice(0, 10));
    const nA = data.aktual.length, kosong = (n: number) => Array(n).fill(null);
    // ramalan disambung ke titik aktual terakhir supaya garisnya tidak terputus
    const sambung = data.aktual[nA - 1].harga;
    return {
      ...dasar,
      tooltip: { ...dasar.tooltip, valueFormatter: (v: number | null) => (v == null ? "-" : fmtRp(v)) },
      xAxis: { type: "category", data: tgl, boundaryGap: false, axisLine: { lineStyle: { color: GARIS } },
               axisLabel: { formatter: (v: string) => new Date(v).toLocaleDateString("id-ID", { month: "short" }), interval: 29 } },
      yAxis: sumbuY,
      series: [
        { name: "batas bawah", type: "line", data: [...kosong(nA - 1), sambung, ...data.ramalan.map((d) => d.bawah)],
          stack: "pita", symbol: "none", lineStyle: { opacity: 0 }, tooltip: { show: false } },
        { name: "Kisaran 80%", type: "line", stack: "pita", symbol: "none", lineStyle: { opacity: 0 },
          areaStyle: { color: RAMALAN, opacity: 0.16 }, itemStyle: { color: "#efc6b4" },
          data: [...kosong(nA - 1), 0, ...data.ramalan.map((d) => d.atas - d.bawah)] },
        { name: "Harga aktual", type: "line", data: [...data.aktual.map((d) => d.harga), ...kosong(data.ramalan.length)],
          symbol: "none", lineStyle: { color: AKTUAL, width: 2.2 }, itemStyle: { color: AKTUAL } },
        { name: "Ramalan", type: "line", data: [...kosong(nA - 1), sambung, ...data.ramalan.map((d) => d.yhat)],
          symbol: "none", lineStyle: { color: RAMALAN, width: 2.2, type: "dashed" }, itemStyle: { color: RAMALAN } },
      ],
      legend: { ...dasar.legend, data: ["Harga aktual", "Ramalan", "Kisaran 80%"] },
    };
  })(), [data]);
  const ref = useChart(opsi);
  return <div ref={ref} style={{ height: tinggi }} role="img" aria-label="Grafik harga aktual 180 hari dan ramalan 30 hari dengan kisaran 80%" />;
}

export function GrafikMusiman({ data, tinggi = 300 }: { data: Musiman | null; tinggi?: number }) {
  const opsi = useMemo(() => data && {
    ...dasar,
    tooltip: { ...dasar.tooltip, valueFormatter: (v: number | null) => (v == null ? "-" : fmtRp(v)) },
    xAxis: { type: "category", data: Array.from({ length: 53 }, (_, i) => i + 1), boundaryGap: false,
             axisLabel: { formatter: (v: string) => `M${v}`, interval: 7 }, axisLine: { lineStyle: { color: GARIS } } },
    yAxis: sumbuY,
    series: [2024, 2025, 2026].map((th) => {
      const per = Object.fromEntries(data.filter((d) => d.tahun === th).map((d) => [d.minggu, d.harga]));
      return { name: String(th), type: "line", symbol: "none", connectNulls: false,
               lineStyle: { color: TAHUN[th], width: th === 2026 ? 2.6 : 1.8 }, itemStyle: { color: TAHUN[th] },
               data: Array.from({ length: 53 }, (_, i) => per[i + 1] ?? null) };
    }),
  }, [data]);
  const ref = useChart(opsi);
  return <div ref={ref} style={{ height: tinggi }} role="img" aria-label="Harga rata-rata per minggu untuk tahun 2024, 2025, dan 2026" />;
}
