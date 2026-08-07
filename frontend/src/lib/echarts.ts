/**
 * ECharts 按需注册：只引入项目实际用到的图表与组件
 * （柱状图/折线图/饼图 + Tooltip/Grid/Legend + Canvas 渲染器）
 * 相比全量引入可显著减小 bundle 体积。
 */
import * as echarts from "echarts/core";
import { BarChart, LineChart, PieChart } from "echarts/charts";
import { GridComponent, TooltipComponent, LegendComponent } from "echarts/components";
import { CanvasRenderer } from "echarts/renderers";

echarts.use([
  BarChart,
  LineChart,
  PieChart,
  GridComponent,
  TooltipComponent,
  LegendComponent,
  CanvasRenderer,
]);

export default echarts;
