import { useState } from "react";
import { ChevronDown, ChevronUp } from "lucide-react";
import { INTENT_LABEL } from "../lib/intents";

interface Props {
  intent: string;
  sql?: string;
  hasSafetyCheck?: boolean;
  hasResult?: boolean;
}

export default function ReasoningChain({ intent, sql, hasSafetyCheck = true, hasResult = false }: Props) {
  const [expanded, setExpanded] = useState(false);

  const steps = [
    {
      label: "意图识别",
      detail: INTENT_LABEL[intent] || intent || "智能问答",
      done: true,
    },
    {
      label: "SQL 生成",
      detail: sql ? `已生成 ${sql.length} 字符` : "流式生成中…",
      done: !!sql,
    },
    {
      label: "安全校验",
      detail: hasSafetyCheck ? "S1/S2/S3 三层校验通过" : "待校验",
      done: hasSafetyCheck,
    },
    {
      label: "结果分析",
      detail: hasResult ? "分析完成" : "待执行",
      done: hasResult,
    },
  ];

  const doneCount = steps.filter((s) => s.done).length;

  return (
    <div className="reasoning-chain">
      <div className="rc-header" onClick={() => setExpanded(!expanded)}>
        <span>🧠 AI 推理链路 ({doneCount}/{steps.length} 步)</span>
        {expanded ? <ChevronUp size={14} /> : <ChevronDown size={14} />}
      </div>
      {expanded && (
        <div className="rc-body">
          {steps.map((step, i) => (
            <div key={i} className="rc-step">
              <div className="rc-step-icon">{step.done ? "✓" : i + 1}</div>
              <div>
                <div className="rc-step-label">{step.label}</div>
                <div className="rc-step-detail">{step.detail}</div>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
