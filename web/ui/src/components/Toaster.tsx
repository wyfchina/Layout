import { useEffect } from 'react';

import { useWorkbench } from '../store/useWorkbench';

export function Toaster() {
  const toasts = useWorkbench((s) => s.toasts);
  const dismissToast = useWorkbench((s) => s.dismissToast);

  useEffect(() => {
    const timers = toasts.map((toast) =>
      window.setTimeout(() => useWorkbench.getState().dismissToast(toast.id), 4500),
    );
    return () => {
      timers.forEach((timer) => window.clearTimeout(timer));
    };
  }, [toasts]);

  if (toasts.length === 0) return null;

  return (
    <div className="toaster">
      {toasts.map((toast) => (
        <div
          key={toast.id}
          className={`toast ${toast.kind}`}
          role="status"
          onClick={() => dismissToast(toast.id)}
        >
          {toast.message}
        </div>
      ))}
    </div>
  );
}
