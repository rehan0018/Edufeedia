import React, { useRef, useState } from 'react';
import { Lock, X, AlertCircle } from 'lucide-react';
import { verifyParentPin } from '../services/api';
import { useDialogA11y } from '../hooks/useDialogA11y';

export default function ParentGateModal({ isOpen, onClose, onSuccess }) {
  const [pin, setPin] = useState('');
  const [error, setError] = useState('');
  const [lockedSeconds, setLockedSeconds] = useState(0);
  const [loading, setLoading] = useState(false);
  const pinInputRef = useRef(null);
  const dialogRef = useDialogA11y(isOpen, onClose, pinInputRef);

  if (!isOpen) return null;

  const handleSubmitPin = async (e) => {
    e.preventDefault();
    if (!/^\d{4,6}$/.test(pin.trim())) {
      setError('Please enter your 4–6 digit parent security PIN.');
      return;
    }
    try {
      setLoading(true);
      setError('');
      const res = await verifyParentPin(pin.trim());
      if (res.verified) {
        setPin('');
        setLockedSeconds(0);
        if (onSuccess) onSuccess(res.step_up_token || null);
        onClose();
      } else {
        setLockedSeconds(res.locked_until_seconds || 0);
        setError(
          res.locked_until_seconds
            ? `Too many incorrect attempts. Try again in ${Math.ceil(res.locked_until_seconds / 60)} minute(s).`
            : (res.message || 'Incorrect parent PIN. Please try again.')
        );
      }
    } catch (err) {
      setError(err.message || 'PIN verification failed. Please try again.');
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="parent-gate-title">
      <div ref={dialogRef} className="kids-card" style={{ maxWidth: '420px', width: '100%', padding: '32px 28px', textAlign: 'center', position: 'relative' }}>
        <button
          type="button"
          onClick={onClose}
          aria-label="Close parent gate"
          style={{ position: 'absolute', top: '18px', right: '18px', background: 'none', border: 'none', cursor: 'pointer', color: 'var(--text-muted)' }}
        >
          <X size={22} />
        </button>

        <div style={{
          width: '64px', height: '64px', borderRadius: '50%',
          background: 'rgba(232, 90, 79, 0.15)', color: '#E85A4F',
          display: 'flex', alignItems: 'center', justifyContent: 'center', margin: '0 auto 16px auto'
        }}>
          <Lock size={32} />
        </div>

        <h2 id="parent-gate-title" style={{ fontSize: '1.4rem', fontWeight: 800, marginBottom: '6px' }}>
          Parent Verification Gate
        </h2>
        <p style={{ fontSize: '0.9rem', color: 'var(--text-secondary)', marginBottom: '22px' }}>
          Enter your server-verified parent security PIN to unlock controls or exit Kids Mode.
        </p>

        {error && (
          <div role="alert" style={{
            background: 'rgba(232, 90, 79, 0.1)', border: '1px solid #E85A4F', color: '#E85A4F',
            padding: '10px 14px', borderRadius: '14px', fontSize: '0.85rem', marginBottom: '18px',
            display: 'flex', alignItems: 'center', gap: '8px', textAlign: 'left'
          }}>
            <AlertCircle size={18} style={{ flexShrink: 0 }} />
            <span>{error}</span>
          </div>
        )}

        <form onSubmit={handleSubmitPin}>
          <div style={{ marginBottom: '20px' }}>
            <input
              ref={pinInputRef}
              type="password"
              inputMode="numeric"
              pattern="[0-9]*"
              maxLength={6}
              value={pin}
              onChange={(e) => setPin(e.target.value.replace(/\D/g, ''))}
              placeholder="Enter PIN"
              autoFocus
              disabled={lockedSeconds > 0}
              style={{
                fontSize: '1.6rem', letterSpacing: '8px', textAlign: 'center',
                padding: '12px 16px', borderRadius: '16px', border: '2px solid #E2DED0',
                width: '100%', background: 'var(--bg-main)', fontWeight: 800
              }}
            />
          </div>

          <button
            type="submit"
            disabled={loading || lockedSeconds > 0}
            className="kids-btn-fun"
            style={{ width: '100%', justifyContent: 'center' }}
          >
            {loading ? 'Verifying...' : lockedSeconds > 0 ? 'Temporarily Locked' : 'Verify & Unlock'}
          </button>
        </form>
      </div>
    </div>
  );
}
