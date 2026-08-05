import { useState } from "react";
import { Send, Loader2 } from "lucide-react";

interface Props {
  onSend: (question: string) => void;
  loading: boolean;
}

export default function ChatInput({ onSend, loading }: Props) {
  const [input, setInput] = useState("");

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!input.trim() || loading) return;
    onSend(input.trim());
    setInput("");
  };

  return (
    <form onSubmit={handleSubmit} className="chat-input">
      <input
        type="text"
        value={input}
        onChange={(e) => setInput(e.target.value)}
        placeholder="输入你的分析问题，例如：统计 2024 年第一季度各部门销售额"
        disabled={loading}
        className="input-field"
      />
      <button type="submit" disabled={loading || !input.trim()} className="send-btn">
        {loading ? <Loader2 size={16} className="spin" /> : <Send size={16} />}
        {loading ? "分析中" : "发送"}
      </button>
    </form>
  );
}
