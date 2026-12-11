// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from "react";

interface ToastMsg {
  id: number;
  text: string;
  bad?: boolean;
}

type Say = (text: string, opts?: { bad?: boolean }) => void;

const ToastContext = createContext<Say>(() => {});

/** The statusline from the mock: short messages at the bottom of the screen that clear themselves. */
export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<ToastMsg[]>([]);
  const say = useCallback<Say>((text, opts) => {
    setItems((xs) => [...xs.slice(-2), { id: Date.now() + Math.random(), text, bad: opts?.bad }]);
  }, []);
  return (
    <ToastContext.Provider value={say}>
      {children}
      <div className="toasts" aria-live="polite">
        {items.map((t) => (
          <Toast key={t.id} msg={t} onDone={() => setItems((xs) => xs.filter((x) => x.id !== t.id))} />
        ))}
      </div>
    </ToastContext.Provider>
  );
}

function Toast({ msg, onDone }: { msg: ToastMsg; onDone: () => void }) {
  const done = useRef(onDone);
  done.current = onDone;
  useEffect(() => {
    const t = setTimeout(() => done.current(), msg.bad ? 6000 : 3200);
    return () => clearTimeout(t);
  }, [msg]);
  return (
    <div className={msg.bad ? "statusline bad" : "statusline"} role={msg.bad ? "alert" : "status"}>
      {msg.text}
    </div>
  );
}

export function useToast(): Say {
  return useContext(ToastContext);
}
