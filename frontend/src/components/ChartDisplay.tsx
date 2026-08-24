import { useRef } from "react";
import ReactECharts from "echarts-for-react";
import { BarChart3, Download, LineChart, PieChart } from "lucide-react";
import type { ChartConfig } from "../types";
import echarts from "../lib/echarts";

interface Props {
  chart: ChartConfig | null;
  rows: (string | number)[][];
}

/* ── 品牌配色系统 ── */
const PALETTE = [
  "#6366f1", // indigo
  "#8b5cf6", // violet
  "#0ea5e9", // sky
  "#10b981", // emerald
  "#f59e0b", // amber
  "#ef4444", // red
  "#ec4899", // pink
  "#14b8a6", // teal
];

const AREA_GRADIENTS = PALETTE.map((color) => [
  { offset: 0, color: color + "30" },  // 20% opacity
  { offset: 1, color: color + "03" },  // ~1% opacity
]);

/* ── 通用样式 ── */
const COMMON_AXIS_STYLE = {
  axisLine: { lineStyle: { color: "#e2e8f0" } },
  axisTick: { lineStyle: { color: "#e2e8f0" } },
  axisLabel: { color: "#64748b", fontSize: 12 },
  splitLine: { lineStyle: { color: "#f1f5f9", type: "dashed" as const } },
};

const COMMON_TOOLTIP = {
  backgroundColor: "rgba(255,255,255,0.96)",
  borderColor: "#e2e8f0",
  borderWidth: 1,
  textStyle: { color: "#1e293b", fontSize: 13 },
  extraCssText: "box-shadow: 0 4px 20px rgba(0,0,0,0.08); border-radius: 10px; padding: 10px 14px;",
};

/* ── 共享网格与图例 ── */
const COMMON_GRID = { left: "3%", right: "4%", bottom: "10%", top: "8%", containLabel: true };
const COMMON_GRID_MANY = { left: "3%", right: "4%", bottom: "14%", top: "8%", containLabel: true };
const COMMON_LEGEND = { textStyle: { color: "#64748b", fontSize: 12 }, itemWidth: 12, itemHeight: 8 };
const COMMON_LEGEND_CIRCLE = { ...COMMON_LEGEND, icon: "circle" as const, itemWidth: 8, itemHeight: 8, itemGap: 16 };

export default function ChartDisplay({ chart, rows }: Props) {
  const chartRef = useRef<ReactECharts>(null);

  if (!chart) return null;

  const option = buildEChartOption(chart, rows);

  const handleExport = () => {
    const instance = chartRef.current?.getEchartsInstance();
    if (!instance) return;
    // 动画未完成时导出的 PNG 会缺失数据内容（只剩坐标轴）：先强制结束动画到最终帧
    // zrender 的 Animation.finish 未在类型中暴露，运行时存在，故用类型断言
    try { (instance.getZr().animation as unknown as { finish: () => void }).finish(); } catch { /* ignore */ }
    const url = instance.getDataURL({
      type: "png",
      pixelRatio: 2,
      backgroundColor: "#ffffff",
    });
    const a = document.createElement("a");
    a.href = url;
    a.download = `chart-${chart.type}-${Date.now()}.png`;
    a.click();
  };

  const icon =
    chart.type === "bar" ? <BarChart3 size={14} /> :
    chart.type === "line" ? <LineChart size={14} /> : <PieChart size={14} />;
  const title =
    chart.type === "bar" ? "柱状图" : chart.type === "line" ? "折线图" : "饼图";

  return (
    <div className="chart-container">
      <div className="chart-title">
        {icon} {title}
        <button className="chart-export-btn" onClick={handleExport} title="导出为 PNG 图片">
          <Download size={13} /> 导出
        </button>
      </div>
      <ReactECharts
        ref={chartRef}
        echarts={echarts}
        option={option}
        style={{ height: 360 }}
        opts={{ renderer: "canvas" }}
      />
    </div>
  );
}

function buildEChartOption(chart: ChartConfig, rows: (string | number)[][]): unknown {
  const { type, config } = chart;

  switch (type) {
    case "bar":
      return buildBarChart(config, rows);
    case "line":
      return buildLineChart(config, rows);
    case "pie":
      return buildPieChart(config, rows);
    default:
      return {};
  }
}

function buildBarChart(config: Record<string, unknown>, rows: (string | number)[][]) {
  const yFields = (config.yFields || [config.yField]) as string[];

  return {
    color: PALETTE,
    tooltip: { ...COMMON_TOOLTIP, trigger: "axis" as const, confine: true, axisPointer: { type: "shadow" as const, shadowStyle: { color: "rgba(99,102,241,0.04)" } } },
    legend: { ...COMMON_LEGEND, icon: "roundRect", bottom: 0 },
    grid: rows.length > 6 ? COMMON_GRID_MANY : COMMON_GRID,
    xAxis: {
      type: "category" as const,
      data: rows.map((r) => r[0] as string),
      ...COMMON_AXIS_STYLE,
      axisLabel: {
        ...COMMON_AXIS_STYLE.axisLabel,
        rotate: rows.length > 6 ? 30 : 0,
        interval: rows.length > 50 ? Math.ceil(rows.length / 25) : 0,
      },
    },
    yAxis: { type: "value" as const, ...COMMON_AXIS_STYLE },
    animationDuration: 800,
    animationEasing: "cubicOut",
    series: yFields.map((field, i) => ({
      name: field,
      type: "bar" as const,
      data: rows.map((r) => r[1 + i] as number),
      barMaxWidth: 40,
      itemStyle: {
        borderRadius: [6, 6, 0, 0],
        color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [
          { offset: 0, color: PALETTE[i % PALETTE.length] },
          { offset: 1, color: PALETTE[i % PALETTE.length] + "60" },
        ]),
      },
      emphasis: { itemStyle: { shadowBlur: 10, shadowColor: "rgba(0,0,0,0.1)" } },
      sampling: rows.length > 100 ? "lttb" : undefined,
    })),
  };
}

function buildLineChart(config: Record<string, unknown>, rows: (string | number)[][]) {
  const yFields = (config.yFields || [config.yField]) as string[];

  return {
    color: PALETTE,
    tooltip: {
      ...COMMON_TOOLTIP,
      trigger: "axis" as const,
      confine: true,
      axisPointer: { type: "line" as const, lineStyle: { color: "#6366f1", width: 1, type: "dashed" as const } },
    },
    legend: { ...COMMON_LEGEND_CIRCLE, bottom: 0 },
    grid: rows.length > 6 ? COMMON_GRID_MANY : COMMON_GRID,
    xAxis: {
      type: "category" as const,
      boundaryGap: false,
      data: rows.map((r) => r[0] as string),
      ...COMMON_AXIS_STYLE,
      axisLabel: {
        ...COMMON_AXIS_STYLE.axisLabel,
        interval: rows.length > 50 ? Math.ceil(rows.length / 25) : 0,
      },
    },
    yAxis: { type: "value" as const, ...COMMON_AXIS_STYLE },
    animationDuration: 1000,
    animationEasing: "cubicInOut",
    series: yFields.map((field, i) => ({
      name: field,
      type: "line" as const,
      data: rows.map((r) => r[1 + i] as number),
      smooth: 0.35,
      symbol: "circle",
      symbolSize: 6,
      showSymbol: rows.length <= 100,
      sampling: "lttb",
      lineStyle: { width: 2.5, color: PALETTE[i % PALETTE.length] },
      itemStyle: { color: PALETTE[i % PALETTE.length], borderWidth: 2, borderColor: "#fff" },
      emphasis: {
        scale: true,
        itemStyle: { shadowBlur: 8, shadowColor: PALETTE[i % PALETTE.length] + "60" },
      },
      areaStyle: {
        color: new echarts.graphic.LinearGradient(0, 0, 0, 1, AREA_GRADIENTS[i % AREA_GRADIENTS.length]),
      },
    })),
  };
}

function buildPieChart(config: Record<string, unknown>, rows: (string | number)[][]) {
  const valueField = config.valueField as string;

  return {
    color: PALETTE,
    tooltip: {
      ...COMMON_TOOLTIP,
      trigger: "item" as const,
      confine: true,
      formatter: "{b}<br/><b>{c}</b> ({d}%)",
    },
    legend: {
      orient: "vertical" as const,
      right: 12,
      top: "center",
      textStyle: { color: "#64748b", fontSize: 12 },
      icon: "circle",
      itemWidth: 8,
      itemHeight: 8,
      itemGap: 12,
    },
    animationDuration: 800,
    animationEasing: "cubicOut",
    series: [
      {
        name: valueField,
        type: "pie" as const,
        radius: ["42%", "72%"],
        center: ["38%", "50%"],
        label: {
          formatter: "{b}: {d}%",
          fontSize: 12,
          color: "#475569",
          lineHeight: 18,
        },
        labelLine: {
          show: rows.length <= 30,
          lineStyle: { color: "#cbd5e1" },
          length: 16,
          length2: 12,
        },
        emphasis: {
          scaleSize: 6,
          itemStyle: { shadowBlur: 16, shadowColor: "rgba(0,0,0,0.12)" },
        },
        itemStyle: {
          borderColor: "#fff",
          borderWidth: 2,
          borderRadius: 4,
        },
        data: rows.map((r) => ({
          name: r[0] as string,
          value: r[1] as number,
        })),
      },
    ],
  };
}
