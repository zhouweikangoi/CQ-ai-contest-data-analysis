import type { DomainInfo } from "../types";

/** 内置数据域示例问题（欢迎页快速开始 + 聊天栏示例共用） */
export const EXAMPLES: Record<string, string[]> = {
  finance: [
    "统计不同类型的客户数量",
    "列出所有姓王的客户信息",
    "找出总资产超过1000万的客户",
    "显示每个客户经理管理的客户数量",
  ],
  healthcare: [
    "查下咱医院有多少个科室",
    "列出所有姓张的患者名字和手机号",
    "统计各科室的就诊人数",
    "查出库存不足的药品",
  ],
  telecom: [
    "找出所有在北京的用户",
    "列出所有欠费的用户",
    "统计各类产品的订购数量",
    "显示本月通话时长前10的用户",
  ],
};

/** 内置数据域图标 */
export const DOMAIN_ICONS: Record<string, string> = {
  finance: "💰",
  healthcare: "🏥",
  telecom: "📡",
};

/** 域图标 + 名称（下拉框/卡片共用；自定义域无图标时用 📂） */
export function domainLabel(d: DomainInfo): string {
  return `${DOMAIN_ICONS[d.key] || "📂"} ${d.label}`;
}
