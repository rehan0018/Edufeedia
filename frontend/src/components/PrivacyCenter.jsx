import React, { useEffect, useState } from 'react';
import { ShieldCheck, Download, Trash2, CheckCircle2, AlertCircle, KeyRound, Lock } from 'lucide-react';
import {
  fetchConsentStatus,
  requestParentVerification,
  verifyParentOtp,
  revokeParentalConsent,
  exportMyData,
  deleteMyData,
  clearAuthSession,
} from '../services/api';
import { t } from '../i18n';

export default function PrivacyCenter({ user, lang = 'en', onAccountErased }) {
  const [status, setStatus] = useState(null);
  const [parentEmail, setParentEmail] = useState('');
  const [otpCode, setOtpCode] = useState('');
  const [studentId, setStudentId] = useState('');
  const [confirmDelete, setConfirmDelete] = useState('');
  const [loading, setLoading] = useState(true);
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');

  const loadStatus = async () => {
    setLoading(true);
    setError('');
    try {
      const data = await fetchConsentStatus(studentId || null);
      setStatus(data);
    } catch (err) {
      setError(err.message || 'Unable to load privacy status.');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadStatus();
  }, []);

  const handleRequestOtp = async (e) => {
    e.preventDefault();
    setError('');
    setMessage('');
    try {
      await requestParentVerification(parentEmail.trim(), studentId.trim() || null);
      setMessage('Verification OTP sent to the guardian email address.');
    } catch (err) {
      setError(err.message || 'Failed to send verification OTP.');
    }
  };

  const handleVerifyOtp = async (e) => {
    e.preventDefault();
    setError('');
    setMessage('');
    try {
      await verifyParentOtp(parentEmail.trim(), otpCode.trim(), studentId.trim() || null);
      setMessage('Guardian consent verified and recorded.');
      setOtpCode('');
      await loadStatus();
    } catch (err) {
      setError(err.message || 'OTP verification failed.');
    }
  };

  const handleRevoke = async () => {
    if (!parentEmail.trim()) {
      setError('Enter the guardian email to confirm consent withdrawal.');
      return;
    }
    setError('');
    setMessage('');
    try {
      await revokeParentalConsent(parentEmail.trim(), studentId.trim() || null);
      setMessage('Consent withdrawn. AI tutoring and personalization are now locked.');
      await loadStatus();
    } catch (err) {
      setError(err.message || 'Failed to withdraw consent.');
    }
  };

  const handleExport = async () => {
    setError('');
    setMessage('');
    try {
      const data = await exportMyData();
      const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `edufeedia_data_export_${user?.id || 'me'}.json`;
      a.click();
      URL.revokeObjectURL(url);
      setMessage('Personal data export downloaded.');
    } catch (err) {
      setError(err.message || 'Data export failed.');
    }
  };

  const handleErase = async () => {
    if (confirmDelete.trim().toUpperCase() !== 'DELETE') {
      setError('Type DELETE to permanently confirm erasure.');
      return;
    }
    setError('');
    try {
      await deleteMyData(studentId.trim() || null);
      if (!studentId.trim() || studentId.trim() === user?.id) {
        clearAuthSession();
        if (onAccountErased) onAccountErased();
      } else {
        setMessage('Student data permanently erased and anonymized.');
        setConfirmDelete('');
      }
    } catch (err) {
      setError(err.message || 'Data erasure request failed.');
    }
  };

  return (
    <div style={{ maxWidth: '860px', margin: '0 auto', padding: '24px', display: 'flex', flexDirection: 'column', gap: '18px' }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
        <ShieldCheck size={26} color="var(--brand-primary)" />
        <div>
          <h1 style={{ margin: 0, fontSize: '1.45rem', fontWeight: 800 }}>{t('privacy.title', lang)}</h1>
          <p style={{ margin: 0, fontSize: '0.85rem', color: 'var(--text-secondary)' }}>
            Manage verifiable guardian consent, download your learning records, or exercise your right to erasure.
          </p>
        </div>
      </div>

      {error && (
        <div role="alert" style={{ padding: '12px 14px', borderRadius: '12px', background: 'rgba(239,68,68,0.1)', border: '1px solid #ef4444', color: '#dc2626', display: 'flex', gap: '8px', alignItems: 'center' }}>
          <AlertCircle size={18} /> <span>{error}</span>
        </div>
      )}
      {message && (
        <div style={{ padding: '12px 14px', borderRadius: '12px', background: 'rgba(16,185,129,0.1)', border: '1px solid #10b981', color: '#059669', display: 'flex', gap: '8px', alignItems: 'center' }}>
          <CheckCircle2 size={18} /> <span>{message}</span>
        </div>
      )}

      <section className="glass-panel" style={{ padding: '22px' }}>
        <h2 style={{ margin: '0 0 10px 0', fontSize: '1.1rem' }}>Current Consent Status</h2>
        {loading ? (
          <p>Loading consent status...</p>
        ) : status ? (
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))', gap: '12px', fontSize: '0.9rem' }}>
            <div><strong>Status:</strong> {status.consent_status}</div>
            <div><strong>Age Band:</strong> {status.age_band}</div>
            <div><strong>Policy Version:</strong> {status.privacy_policy_version}</div>
            <div><strong>Targeted Ads:</strong> {status.targeted_advertising_blocked ? 'Blocked' : 'Allowed'}</div>
            <div><strong>3rd-Party Tracking:</strong> {status.third_party_tracking_blocked ? 'Blocked' : 'Allowed'}</div>
            <div><strong>Scopes:</strong> {(status.consent_scope || []).join(', ') || 'None granted'}</div>
          </div>
        ) : null}
      </section>

      <section className="glass-panel" style={{ padding: '22px' }}>
        <h2 style={{ margin: '0 0 12px 0', fontSize: '1.1rem', display: 'flex', alignItems: 'center', gap: '8px' }}>
          <KeyRound size={18} /> Verifiable Guardian Consent (Email OTP)
        </h2>
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))', gap: '10px', marginBottom: '12px' }}>
          <input
            type="email"
            placeholder="Guardian email address"
            value={parentEmail}
            onChange={(e) => setParentEmail(e.target.value)}
            style={{ padding: '10px', borderRadius: '10px', border: '1px solid var(--border-subtle)', background: 'var(--bg-main)' }}
          />
          {user?.role !== 'student' && (
            <input
              type="text"
              placeholder="Student ID (optional for linked parent)"
              value={studentId}
              onChange={(e) => setStudentId(e.target.value)}
              style={{ padding: '10px', borderRadius: '10px', border: '1px solid var(--border-subtle)', background: 'var(--bg-main)' }}
            />
          )}
        </div>
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: '10px', alignItems: 'center' }}>
          <button type="button" className="btn btn-primary btn-sm" onClick={handleRequestOtp}>Send OTP</button>
          <input
            type="text"
            maxLength={6}
            placeholder="6-digit OTP"
            value={otpCode}
            onChange={(e) => setOtpCode(e.target.value)}
            style={{ padding: '8px 10px', borderRadius: '10px', border: '1px solid var(--border-subtle)', width: '140px', background: 'var(--bg-main)' }}
          />
          <button type="button" className="btn btn-outline btn-sm" onClick={handleVerifyOtp}>Verify OTP</button>
          {(user?.role === 'parent' || user?.role === 'school_admin') && (
            <button type="button" className="btn btn-outline btn-sm" onClick={handleRevoke} style={{ color: '#dc2626', borderColor: '#dc2626' }}>
              <Lock size={14} /> Withdraw Consent
            </button>
          )}
        </div>
      </section>

      <section className="glass-panel" style={{ padding: '22px', display: 'flex', flexWrap: 'wrap', gap: '16px', justifyContent: 'space-between', alignItems: 'center' }}>
        <div>
          <h2 style={{ margin: '0 0 4px 0', fontSize: '1.05rem' }}>Export My Data</h2>
          <p style={{ margin: 0, fontSize: '0.84rem', color: 'var(--text-secondary)' }}>Download a machine-readable JSON copy of your profile, quizzes, progress, and schedules.</p>
        </div>
        <button type="button" className="btn btn-outline" onClick={handleExport}>
          <Download size={16} /> Download JSON Export
        </button>
      </section>

      <section className="glass-panel" style={{ padding: '22px', border: '1px solid rgba(239,68,68,0.4)' }}>
        <h2 style={{ margin: '0 0 6px 0', fontSize: '1.05rem', color: '#dc2626', display: 'flex', alignItems: 'center', gap: '8px' }}>
          <Trash2 size={18} /> Erase Personal Data
        </h2>
        <p style={{ margin: '0 0 12px 0', fontSize: '0.84rem', color: 'var(--text-secondary)' }}>
          Permanently deletes learning records and anonymizes the account while preserving a compliance tombstone. Type <strong>DELETE</strong> to confirm.
        </p>
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: '10px' }}>
          <input
            type="text"
            placeholder="Type DELETE"
            value={confirmDelete}
            onChange={(e) => setConfirmDelete(e.target.value)}
            style={{ padding: '8px 12px', borderRadius: '10px', border: '1px solid #ef4444', background: 'var(--bg-main)' }}
          />
          <button type="button" className="btn btn-outline" onClick={handleErase} style={{ color: '#dc2626', borderColor: '#dc2626' }}>
            <Trash2 size={15} /> Permanently Erase
          </button>
        </div>
      </section>
    </div>
  );
}
