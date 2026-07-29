interface Props {
  columns: string[];
  rows: (string | number)[][];
}

export default function ResultTable({ columns, rows }: Props) {
  if (!columns.length) return null;

  return (
    <div className="result-table-wrapper">
      <table className="result-table">
        <thead>
          <tr>
            {columns.map((col, i) => (
              <th key={i}>{col}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, i) => (
            <tr key={i}>
              {row.map((cell, j) => (
                <td key={j}>
                  {typeof cell === "number" ? cell.toLocaleString() : String(cell)}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
      <div className="result-count">共 {rows.length} 条结果</div>
    </div>
  );
}
