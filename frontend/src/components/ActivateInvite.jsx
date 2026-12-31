import React, { useState } from 'react';
import { KeyRound, CheckCircle2, AlertCircle, ShieldCheck, ArrowLeft } from 'lucide-react';
import { apiActivateInvite, apiResetPassword } from '../services/api';

/**
 * Handles deep-linked emailed flows (C23/D1):
 *   /activate?token=...
 *   /reset-password?token=...
 */
export default function ActivateInvite({ mode = 'activate', initialToken = '', onDone }) {
  const [token, setToken] = useState(initialToken);
  const [password, setPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [firstName, setFirstName] = useState('');
  const [lastName, setLastName] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [success, setSuccess] = useState('');

  const isReset = mode === 'reset';

  const handleSubmit = async (e) => {
    e.preventDefault();
    setError('');
    setSuccess('');
    if (!token.trim()) {
      setError('A valid token from your email link is required.');
      return;
    }
    if (password.length < 8 || password.length > 72) {
      setError('Password must be between 8 and 72 characters.');
      return;
    }
    if (password !== confirmPassword) {
      setError('Passwords do not match.');
      return;
    }
    setLoading(true);
    try {
      if (isReset) {
        const res = await apiResetPassword(token.trim(), password);
        setSuccess(res.message || 'Password reset successfully. You may now sign in.');
      } else {
        const res = await apiActivateInvite(token.trim(), password, firstName.trim(), lastName.trim());
        setSuccess(res.message || 'Account activated! Please sign in with your new password.');
      }
    } catch (err) {
      setError(err.message || 'Unable to complete request. The link may have expired.');
    } finally {
      setLoading(false);
    }
  };

  return (
    <div style={{ minHeight: '100vh', display: 'flex', alignItems: 'center', justifyContent: 'center', padding: '24px' }}>
      <div className="glass-panel" style={{ maxWidth: '460px', width: '100%', padding: '32px' }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: '10px', marginBottom: '12px' }}>
          <div style={{ width: '44px', height: '44px', borderRadius: '12px', background: 'rgba(232,90,79,0.12)', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
            {isReset ? <KeyRound size={22} color="var(--brand-primary)" /> : <ShieldCheck size={22} color="var(--brand-primary)" />}
          </div>
          <div>
            <h1 style={{ margin: 0, fontSize: '1.35rem', fontWeight: 800 }}>
              {isReset ? 'Reset Your Password' : 'Activate Your Account'}
            </h1>
            <p style={{ margin: 0, fontSize: '0.85rem', color: 'var(--text-secondary)' }}>
              {isReset ? 'Choose a new strong password for your Edufeedia account.' : 'Complete your staff or guardian invitation to join Edufeedia.'}
            </p>
          </div>
        </div>

        {error && (
          <div role="alert" style={{ background: 'rgba(239,68,68,0.1)', border: '1px solid #ef4444', color: '#dc2626', padding: '10px 14px', borderRadius: '10px', marginBottom: '14px', display: 'flex', gap: '8px', alignItems: 'center', fontSize: '0.88rem' }}>
            <AlertCircle size={18} />
            <span>{error}</span>
          </div>
        )}

        {success ? (
          <div style={{ textAlign: 'center', padding: '16px 0' }}>
            <CheckCircle2 size={44} color="#10b981" style={{ marginBottom: '10px' }} />
            <p style={{ fontWeight: 700, marginBottom: '18px' }}>{success}</p>
            <button type="button" className="btn btn-primary" onClick={onDone}>
              <ArrowLeft size={16} /> Back to Sign In
            </button>
          </div>
        ) : (
          <form onSubmit={handleSubmit} style={{ display: 'flex', flexDirection: 'column', gap: '12px' }}>
            <label style={{ fontSize: '0.85rem', fontWeight: 600 }}>
              {isReset ? 'Reset Token' : 'Invitation Token'}
              <input
                type="text"
                value={token}
                onChange={(e) => setToken(e.target.value)}
                required
                placeholder="Paste token from email"
                style={{ display: 'block', width: '100%', marginTop: '4px', padding: '10px', borderRadius: '10px', border: '1px solid var(--border-subtle)', background: 'var(--bg-main)' }}
              />
            </label>

            {!isReset && (
              <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '10px' }}>
                <label style={{ fontSize: '0.85rem', fontWeight: 600 }}>
                  First Name (optional)
                  <input
                    type="text"
                    value={firstName}
                    onChange={(e) => setFirstName(e.target.value)}
                    style={{ display: 'block', width: '100%', marginTop: '4px', padding: '10px', borderRadius: '10px', border: '1px solid var(--border-subtle)', background: 'var(--bg-main)' }}
                  />
                </label>
                <label style={{ fontSize: '0.85rem', fontWeight: 600 }}>
                  Last Name (optional)
                  <input
                    type="text"
                    value={lastName}
                    onChange={(e) => setLastName(e.target.value)}
                    style={{ display: 'block', width: '100%', marginTop: '4px', padding: '10px', borderRadius: '10px', border: '1px solid var(--border-subtle)', background: 'var(--bg-main)' }}
                  />
                </label>
              </div>
            )}

            <label style={{ fontSize: '0.85rem', fontWeight: 600 }}>
              New Password (8–72 characters)
              <input
                type="password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                required
                minLength={8}
                maxLength={72}
                style={{ display: 'block', width: '100%', marginTop: '4px', padding: '10px', borderRadius: '10px', border: '1px solid var(--border-subtle)', background: 'var(--bg-main)' }}
              />
            </label>

            <label style={{ fontSize: '0.85rem', fontWeight: 600 }}>
              Confirm Password
              <input
                type="password"
                value={confirmPassword}
                onChange={(e) => setConfirmPassword(e.target.value)}
                required
                minLength={8}
                maxLength={72}
                style={{ display: 'block', width: '100%', marginTop: '4px', padding: '10px', borderRadius: '10px', border: '1px solid var(--border-subtle)', background: 'var(--bg-main)' }}
              />
            </label>

            <button type="submit" disabled={loading} className="btn btn-primary" style={{ marginTop: '6px', justifyContent: 'center' }}>
              {loading ? 'Processing...' : isReset ? 'Update Password' : 'Activate Account'}
            </button>
            <button type="button" className="btn btn-outline" onClick={onDone} style={{ justifyContent: 'center' }}>
              <ArrowLeft size={15} /> Back to Sign In
            </button>
          </form>
        )}
      </div>
    </div>
  );
}
