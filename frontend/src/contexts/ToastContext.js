import React, { createContext, useContext, useState, useCallback, useRef } from 'react';

const ToastContext = createContext(null);

let toastId = 0;

export function ToastProvider({ children }) {
  const [toasts, setToasts] = useState([]);
  const timersRef = useRef({});

  // *duration* null: it stays until it is pressed or removed.
  const addToast = useCallback((message, duration = 3000) => {
    const id = ++toastId;
    setToasts(prev => [...prev, { id, message }]);
    if (duration === null) return id;
    timersRef.current[id] = setTimeout(() => {
      setToasts(prev => prev.filter(t => t.id !== id));
      delete timersRef.current[id];
    }, duration);
    return id;
  }, []);

  const removeToast = useCallback((id) => {
    setToasts(prev => prev.filter(t => t.id !== id));
    if (timersRef.current[id]) {
      clearTimeout(timersRef.current[id]);
      delete timersRef.current[id];
    }
  }, []);

  return (
    <ToastContext.Provider value={{ addToast, removeToast }}>
      {children}
      {toasts.length > 0 && (
        <div style={{
          position: 'fixed',
          // Sit above the mobile floating audio player when it's shown:
          // GlobalAudioPlayer publishes its occupied height as
          // --floating-player-offset (0px when absent). #28. Same for the
          // spend-cap banner (--spendcap-banner-offset). #341.
          bottom: 'calc(24px + var(--floating-player-offset, 0px) + var(--spendcap-banner-offset, 0px))',
          left: '50%',
          transform: 'translateX(-50%)',
          zIndex: 9999,
          display: 'flex',
          flexDirection: 'column',
          gap: '8px',
          pointerEvents: 'none',
        }}>
          {toasts.map(toast => (
            <div
              key={toast.id}
              style={{
                background: 'var(--bg-card)',
                border: '1px solid var(--border)',
                borderRadius: '8px',
                padding: '10px 20px',
                fontFamily: 'var(--sans)',
                fontSize: '0.85rem',
                fontWeight: 300,
                color: 'var(--text-secondary)',
                boxShadow: '0 4px 20px rgba(0,0,0,0.3)',
                pointerEvents: 'auto',
                cursor: 'pointer',
                animation: 'toast-in 0.25s ease-out',
              }}
              onClick={() => removeToast(toast.id)}
            >
              {toast.message}
            </div>
          ))}
        </div>
      )}
      <style>{`
        @keyframes toast-in {
          from { opacity: 0; transform: translateY(8px); }
          to { opacity: 1; transform: translateY(0); }
        }
      `}</style>
    </ToastContext.Provider>
  );
}

export function useToast() {
  const ctx = useContext(ToastContext);
  if (!ctx) throw new Error('useToast must be used within ToastProvider');
  return ctx;
}
