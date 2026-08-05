import { useState, useEffect, useCallback } from "react";
import { Dices, Loader2 } from "lucide-react";
import type { TableQaResponse, TableQaTaskInfo } from "../types";
import { askTableQa, fetchTableQaTasks } from "../api/chat";

interface Props {
  onError: (msg: string) => void;
}

export default function TableQaPanel({ onError }: Props) {
  const [tasks, setTasks] = useState<TableQaTaskInfo[]>([]);
  const [task, setTask] = useState("table_query");
  const [questions, setQuestions] = useState<{ id: string; question: string }[]>([]);
  const [selectedQ, setSelectedQ] = useState("");
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState<TableQaResponse | null>(null);

  // 加载任务列表
  useEffect(() => {
    fetchTableQaTasks().then(setTasks).catch(() => {});
  }, []);

  // 切换任务时加载题目
  useEffect(() => {
    if (!task) return;
    fetch(`/api/table-qa/questions?task=${task}&limit=10`)
      .then((r) => r.json())
      .then((data) => {
        if (Array.isArray(data)) {
          setQuestions(data);
          setSelectedQ("");
        }
      })
      .catch(() => {});
  }, [task]);

  const handleAsk = useCallback(async (questionId?: string, question?: string) => {
    setLoading(true);
    setResult(null);
    try {
      const resp = await askTableQa({
        task,
        question_id: questionId,
        question,
      });
      if (resp.error) {
        onError(resp.error);
      } else {
        setResult(resp);
      }
    } catch (err: unknown) {
      onError(err instanceof Error ? err.message : "请求失败");
    } finally {
      setLoading(false);
    }
  }, [task, onError]);

  return (
    <div className="tableqa-panel">
      <div className="tableqa-controls">
        <select
          className="tableqa-task-select"
          value={task}
          onChange={(e) => setTask(e.target.value)}
        >
          {tasks.map((t) => (
            <option key={t.task} value={t.task}>
              {t.label}（{t.count} 题）
            </option>
          ))}
        </select>
        <button
          className="tableqa-random-btn"
          disabled={questions.length === 0 || loading}
          onClick={() => {
            const q = questions[Math.floor(Math.random() * questions.length)];
            if (q) handleAsk(q.id, q.question);
          }}
        >
          <Dices size={15} /> 随机出题
        </button>
      </div>

      {questions.length > 0 && (
        <div className="tableqa-question-list">
          <p className="tableqa-section-title">示例题目（点击作答）：</p>
          {questions.map((q, i) => (
            <button
              key={q.id}
              className="tableqa-question-btn"
              disabled={loading}
              onClick={() => {
                setSelectedQ(q.id);
                handleAsk(q.id, q.question);
              }}
            >
              {i + 1}. {q.question.slice(0, 60)}
              {q.question.length > 60 ? "..." : ""}
            </button>
          ))}
        </div>
      )}

      {loading && <div className="tableqa-loading"><Loader2 size={16} className="spin" /> AI 分析中，请稍候...</div>}

      {result && (
        <div className="tableqa-result">
          <div className="tableqa-result-question">
            <span className="tableqa-result-label">📝 问题</span>
            <p>{result.question}</p>
          </div>
          <div className="tableqa-result-answer">
            <span className="tableqa-result-label">💡 答案</span>
            <p className="tableqa-answer-text">{result.answer}</p>
          </div>
          <div className="tableqa-result-meta">
            <span className={`route-badge ${result.route === "sql" ? "sql" : "direct"}`}>
              {result.route === "sql" ? "SQL 分析路线" : "直接推理路线"}
            </span>
            {result.sql && (
              <details className="tableqa-sql-details">
                <summary>查看 SQL</summary>
                <pre className="tableqa-sql-code">{result.sql}</pre>
              </details>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
