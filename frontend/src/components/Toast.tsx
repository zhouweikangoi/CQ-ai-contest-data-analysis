import { useEffect, useRef, useState } from "react";

/** 全局 Toast 容器：监听 app-toast 事件，自动消失 */
export default function Toast() {
  const [msg, setMsg] = useState<string | null>(null);
  const [show, setShow] = useState(false);
  const timerRef = useRef<number | null>(null);

  useEffect(() => {
    const handler = (e: Event) => {
      setMsg((e as CustomEvent<string>).detail);
      setShow(true);
      if (timerRef.current) window.clearTimeout(timerRef.current);
      timerRef.current = window.setTimeout(() => setShow(false), 2500);
    };
    window.addEventListener("app-toast", handler);
    return () => {
      window.removeEventListener("app-toast", handler);
      if (timerRef.current) window.clearTimeout(timerRef.current);
    };
  }, []);

  if (!msg) return null;
  return <div className={`toast ${show ? "show" : ""}`}>{msg}</div>;
}
