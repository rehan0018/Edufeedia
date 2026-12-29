import React from 'react';
import { AlertCircle, Inbox, ShieldAlert, RefreshCw } from 'lucide-react';

const VARIANT_CONFIG = {
  empty: {
    Icon: Inbox,
    color: 'var(--text-muted)',
    border: '1px solid var(--border-subtle)',
    bg: 'var(--bg-card)',
    defaultTitle: 'Nothing here yet',
  },
  error: {
    Icon: AlertCircle,
    color: 'var(--accent-coral)',
    border: '1px solid var(--accent-coral)',
    bg: 'rgba(232, 90, 79, 0.08)',
    defaultTitle: 'Something went wrong',
  },
  forbidden: {
    Icon: ShieldAlert,
    color: '#D97706',
    border: '1px solid rgba(217, 119, 6, 0.45)',
    bg: 'rgba(217, 119, 6, 0.08)',
    defaultTitle: 'Permission required',
  },
};

export default function StateMessage({
  variant = 'empty',
  title,
  description,
  actionLabel,
  onAction,
  icon: CustomIcon,
}) {
  const cfg = VARIANT_CONFIG[variant] || VARIANT_CONFIG.empty;
  const Icon = CustomIcon || cfg.Icon;

  return (
    <div
      className="glass-panel"
      role={variant === 'error' ? 'alert' : 'status'}
      style={{
        textAlign: 'center',
        padding: '48px 24px',
        border: cfg.border,
        background: cfg.bg,
      }}
    >
      <Icon size={44} color={cfg.color} style={{ margin: '0 auto 14px auto', display: 'block' }} aria-hidden="true" />
      <h3 style={{ fontSize: '1.15rem', fontWeight: 700, marginBottom: '8px', color: 'var(--text-primary)' }}>
        {title || cfg.defaultTitle}
      </h3>
      {description && (
        <p style={{ color: 'var(--text-secondary)', maxWidth: '460px', margin: '0 auto 18px auto', fontSize: '0.92rem' }}>
          {description}
        </p>
      )}
      {actionLabel && onAction && (
        <button type="button" className="btn btn-outline btn-sm" onClick={onAction}>
          {variant === 'error' && <RefreshCw size={14} />}
          {actionLabel}
        </button>
      )}
    </div>
  );
}
