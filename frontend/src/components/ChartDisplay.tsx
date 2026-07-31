import ReactECharts from "echarts-for-react";
import type { ChartConfig } from "../types";

interface Props {
  chart: ChartConfig | null;
  columns: string[];
  rows: (string | number)[][];
}

export default function ChartDisplay({ chart, columns, rows }: Props) {
  if (!chart) return null;

  const option = buildEChartOption(chart, columns, rows);

  return (
    <div className="chart-container">
      <div className="chart-title">
        📊 {chart.type === "bar" ? "柱状图" : chart.type === "line" ? "折线图" : "饼图"}
      </div>
      <ReactECharts option={option} style={{ height: 350 }} />
    </div>
  );
}

function buildEChartOption(chart: ChartConfig, columns: string[], rows: (string | number)[][]): unknown {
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
  const xField = config.xField as string;
  const yFields = (config.yFields || [config.yField]) as string[];

  return {
    tooltip: { trigger: "axis" as const },
    grid: { left: "3%", right: "4%", bottom: "3%", containLabel: true },
    xAxis: {
      type: "category" as const,
      data: rows.map((r) => r[0] as string),
      axisLabel: { rotate: rows.length > 6 ? 30 : 0 },
    },
    yAxis: { type: "value" as const },
    series: yFields.map((field, i) => ({
      name: field,
      type: "bar" as const,
      data: rows.map((r) => r[1 + i] as number),
      itemStyle: { borderRadius: [4, 4, 0, 0] },
    })),
  };
}

function buildLineChart(config: Record<string, unknown>, rows: (string | number)[][]) {
  const yFields = (config.yFields || [config.yField]) as string[];

  return {
    tooltip: { trigger: "axis" as const },
    grid: { left: "3%", right: "4%", bottom: "3%", containLabel: true },
    xAxis: {
      type: "category" as const,
      data: rows.map((r) => r[0] as string),
    },
    yAxis: { type: "value" as const },
    series: yFields.map((field) => ({
      name: field,
      type: "line" as const,
      data: rows.map((r) => r[1] as number),
      smooth: true,
      symbol: "circle",
      symbolSize: 4,
    })),
  };
}

function buildPieChart(config: Record<string, unknown>, rows: (string | number)[][]) {
  const nameField = config.nameField as string;
  const valueField = config.valueField as string;

  return {
    tooltip: { trigger: "item" as const },
    legend: { orient: "vertical" as const, right: 10, top: "center" },
    series: [
      {
        name: valueField,
        type: "pie" as const,
        radius: ["45%", "70%"],
        center: ["40%", "50%"],
        label: { formatter: "{b}: {c} ({d}%)" },
        data: rows.map((r) => ({
          name: r[0] as string,
          value: r[1] as number,
        })),
      },
    ],
  };
}
