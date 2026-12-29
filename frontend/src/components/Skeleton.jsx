import React from 'react';

export function SkeletonBlock({ width = '100%', height = '16px', radius = '10px', style = {} }) {
  return (
    <div
      className="skeleton"
      aria-hidden="true"
      style={{ width, height, borderRadius: radius, ...style }}
    />
  );
}

export function SkeletonCardGrid({ count = 6, label = 'Loading items...' }) {
  return (
    <div role="status" aria-busy="true" aria-live="polite">
      <span className="sr-only">{label}</span>
      <div
        style={{
          display: 'grid',
          gridTemplateColumns: 'repeat(auto-fill, minmax(min(100%, 300px), 1fr))',
          gap: '20px',
        }}
      >
        {Array.from({ length: count }).map((_, i) => (
          <div
            key={i}
            className="glass-panel"
            style={{
              padding: '20px',
              minHeight: '248px',
              display: 'flex',
              flexDirection: 'column',
              justifyContent: 'space-between',
              gap: '14px',
            }}
          >
            <div>
              <SkeletonBlock width="42%" height="22px" radius="12px" style={{ marginBottom: '12px' }} />
              <SkeletonBlock width="88%" height="20px" style={{ marginBottom: '8px' }} />
              <SkeletonBlock width="68%" height="20px" style={{ marginBottom: '14px' }} />
              <SkeletonBlock width="100%" height="14px" style={{ marginBottom: '6px' }} />
              <SkeletonBlock width="90%" height="14px" />
            </div>
            <div>
              <SkeletonBlock width="70%" height="14px" style={{ marginBottom: '12px' }} />
              <div style={{ display: 'flex', gap: '10px' }}>
                <SkeletonBlock width="50%" height="36px" radius="10px" />
                <SkeletonBlock width="50%" height="36px" radius="10px" />
              </div>
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}

export function SkeletonList({ count = 3, rowHeight = '112px', label = 'Loading content...' }) {
  return (
    <div role="status" aria-busy="true" aria-live="polite" style={{ display: 'flex', flexDirection: 'column', gap: '16px' }}>
      <span className="sr-only">{label}</span>
      {Array.from({ length: count }).map((_, i) => (
        <div
          key={i}
          className="glass-panel"
          style={{ padding: '22px 24px', minHeight: rowHeight, display: 'flex', flexDirection: 'column', gap: '12px' }}
        >
          <div style={{ display: 'flex', justifyContent: 'space-between', gap: '12px' }}>
            <SkeletonBlock width="30%" height="18px" radius="12px" />
            <SkeletonBlock width="16%" height="18px" radius="12px" />
          </div>
          <SkeletonBlock width="62%" height="22px" />
          <SkeletonBlock width="92%" height="14px" />
        </div>
      ))}
    </div>
  );
}
