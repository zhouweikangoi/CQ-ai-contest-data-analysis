import { useState } from "react";
import { Code2, ChevronDown, ChevronRight } from "lucide-react";
import SqlCode from "./SqlCode";

interface Props {
  sql: string;
}

export default function SqlDisplay({ sql }: Props) {
  const [collapsed, setCollapsed] = useState(false);

  if (!sql) return null;

  return (
    <div className="sql-display">
      <div className="sql-header" onClick={() => setCollapsed(!collapsed)}>
        <Code2 size={14} />
        生成的 SQL
        {collapsed ? <ChevronRight size={14} /> : <ChevronDown size={14} />}
      </div>
      {!collapsed && <SqlCode sql={sql} />}
    </div>
  );
}
