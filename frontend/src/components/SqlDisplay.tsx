import { useState } from "react";

interface Props {
  sql: string;
}

export default function SqlDisplay({ sql }: Props) {
  const [collapsed, setCollapsed] = useState(false);

  if (!sql) return null;

  return (
    <div className="sql-display">
      <div className="sql-header" onClick={() => setCollapsed(!collapsed)}>
        📝 生成的 SQL {collapsed ? "▶" : "▼"}
      </div>
      {!collapsed && <pre className="sql-code">{sql}</pre>}
    </div>
  );
}
