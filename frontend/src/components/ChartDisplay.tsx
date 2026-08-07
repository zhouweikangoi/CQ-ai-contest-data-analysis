import { useRef } from "react";
import ReactECharts from "echarts-for-react";
import { BarChart3, Download, LineChart, PieChart } from "lucide-react";
import type { ChartConfig } from "../types";
import echarts from "../lib/echarts";

interface Props {
  chart: ChartConfig | null;
  rows: (string | number)[][];
}

export default function ChartDisplay({ chart, rows }: Props) {
  const chartRef = useRef<ReactECharts>(null);

  if (!chart) return null;

  const option = buildEChartOption(chart, rows);

  // 导出当前图表为 PNG 图片
  const handleExport = () => {
    const instance = chartRef.current?.getEchartsInstance();
    if (!instance) return;
    const url = instance.getDataURL({
      type: "png",
      pixelRatio: 2, // 2 倍分辨率，导出更清晰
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
      <ReactECharts ref={chartRef} echarts={echarts} option={option} style={{ height: 350 }} />
    </div>
  );
}

function buildEChartOption(chart: ChartConfig, rows: (string | number)[][]): unknown {
  const { type, config } = chart;

  switch (type) {
    case "bar": {
      return buildBarChart(config, rows);
    }
    case "line": {
      return buildLineChart(config, rows);
    }
    case "pie": {
      return buildPieChart(config, rows);
    }
    default:
      return {};
  }
}

function buildBarChart(config: Record<string, unknown>, rows: (string | number)[][]) {
  const yFields = (config.yFields || [config.yField]) as string[];

  return {
    tooltip: { trigger: "axis" as const, confine: true },
    grid: { left: "3%", right: "4%", bottom: "3%", containLabel: true },
    xAxis: {
      type: "category" as const,
      data: rows.map((r) => r[0] as string),
      axisLabel: {
        rotate: rows.length > 6 ? 30 : 0,
        // 数据点超过 50 个时，标签间隔显示（避免渲染卡顿）
        interval: rows.length > 50 ? Math.ceil(rows.length / 25) : 0,
      },
    },
    yAxis: { type: "value" as const },
    series: yFields.map((field, i) => ({
      name: field,
      type: "bar" as const,
      data: rows.map((r) => r[1 + i] as number),
      itemStyle: { borderRadius: [4, 4, 0, 0] },
      // 大数据点采样（超过 100 个点时自动降采样，保证交互流畅）
      sampling: rows.length > 100 ? "lttb" : undefined,
    })),
  };
}

function buildLineChart(config: Record<string, unknown>, rows: (string | number)[][]) {
  const yFields = (config.yFields || [config.yField]) as string[];

  return {
    tooltip: { trigger: "axis" as const, confine: true },
    grid: { left: "3%", right: "4%", bottom: "3%", containLabel: true },
    xAxis: {
      type: "category" as const,
      data: rows.map((r) => r[0] as string),
      axisLabel: {
        interval: rows.length > 50 ? Math.ceil(rows.length / 25) : 0,
      },
    },
    yAxis: { type: "value" as const },
    series: yFields.map((field) => ({
      name: field,
      type: "line" as const,
      data: rows.map((r) => r[1] as number),
      smooth: true,
      symbol: "circle",
      symbolSize: 4,
      showSymbol: rows.length <= 100, // 大数据点不画符号，避免卡顿
      sampling: "lttb", // 大数据点 LTTB 降采样
    })),
  };
}

function buildPieChart(config: Record<string, unknown>, rows: (string | number)[][]) {
  const valueField = config.valueField as string;

  return {
    tooltip: { trigger: "item" as const, confine: true },
    legend: { orient: "vertical" as const, right: 10, top: "center" },
    series: [
      {
        name: valueField,
        type: "pie" as const,
        radius: ["45%", "70%"],
        center: ["40%", "50%"],
        label: { formatter: "{b}: {c} ({d}%)" },
        // 数据点过多时隐藏标签，hover 才显示
        labelLine: { show: rows.length <= 30 },
        data: rows.map((r) => ({
          name: r[0] as string,
          value: r[1] as number,
        })),
      },
    ],
  };
}
