import React, { useEffect, useState } from 'react';
import { ShieldAlert, Eye, Smartphone, Clock, ShieldCheck, Copy, CheckCircle2, AlertCircle } from 'lucide-react';
import {
  fetchStudentSafetyIncidents,
  fetchChildSafetyIncidents,
  fetchStudentTransparencyLog,
  extendChildScreenTime,
  pairDeviceToken,
} from '../services/api';

/**
 * Compact Guardian Safety, Transparency Log, Screen-Time Extension & Device Pairing Panel
 * (Completes D8/D14/E8/C4/C28 UI paths without bloating ParentDashboard.jsx).
 */
export default function ParentSafetyPanel({ studentId = null, childId = null, onOpenPrivacy }) {
  const [incidents, setIncidents] = useState([]);
  const [transparency, setTransparency] = useState(null);
  const [deviceToken, setDeviceToken] = useState('');
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');

  useEffect(() => {
    setIncidents([]);
    setTransparency(null);
    if (childId) {
      fetchChildSafetyIncidents(childId).then((res) => setIncidents(Array.isArray(res) ? res : [])).catch(() => {});
    } else if (studentId) {
      fetchStudentSafetyIncidents(studentId).then((res) => setIncidents(Array.isArray(res) ? res : [])).catch(() => {});
      fetchStudentTransparencyLog(studentId, 20).then((res) => setTransparency(res)).catch(() => {});
    }
  }, [studentId, childId]);

  const handleExtend = async () => {
    if (!childId) return;
    setError('');
    setMessage('');
    try {
      const res = await extendChildScreenTime(childId, 15);
      setMessage(`Granted +${res.extra_minutes_granted || 15} bonus minutes for today (policy unchanged).`);
    } catch (err) {
      setError(err.message || 'Verify your Parent PIN first to extend screen time.');
    }
  };

  const handlePair = async () => {
    setError('');
    setMessage('');
    try {
      const res = await pairDeviceToken({ childId, studentUserId: studentId });
      setDeviceToken(res.device_token || '');
      setMessage('Device pairing token generated. Paste it into the EduFeedia Safe Shield extension popup.');
    } catch (err) {
      setError(err.message || 'Could not generate device pairing token.');
    }
  };

  return (
    <section className="glass-panel" style={{ padding: '20px', marginTop: '20px', display: 'flex', flexDirection: 'column', gap: '14px' }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', flexWrap: 'wrap', gap: '10px', alignItems: 'center' }}>
        <h3 style={{ margin: 0, display: 'flex', alignItems: 'center', gap: '8px' }}>
          <ShieldAlert size={20} color="var(--brand-primary)" /> Safety Incidents, Transparency & Device Pairing
        </h3>
        <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap' }}>
          {childId && (
            <button type="button" className="btn btn-outline btn-sm" onClick={handleExtend}>
              <Clock size={14} /> +15 min Today
            </button>
          )}
          {(childId || studentId) && (
            <button type="button" className="btn btn-outline btn-sm" onClick={handlePair}>
              <Smartphone size={14} /> Generate Pairing Token
            </button>
          )}
          {onOpenPrivacy && (
            <button type="button" className="btn btn-primary btn-sm" onClick={onOpenPrivacy}>
              <ShieldCheck size={14} /> Privacy Center
            </button>
          )}
        </div>
      </div>

      {error && <div role="alert" style={{ padding: '8px 12px', borderRadius: '8px', background: 'rgba(239,68,68,0.1)', color: '#dc2626', fontSize: '0.84rem', display: 'flex', gap: '6px' }}><AlertCircle size={16} />{error}</div>}
      {message && <div style={{ padding: '8px 12px', borderRadius: '8px', background: 'rgba(16,185,129,0.1)', color: '#059669', fontSize: '0.84rem', display: 'flex', gap: '6px' }}><CheckCircle2 size={16} />{message}</div>}

      {deviceToken && (
        <div style={{ padding: '10px', borderRadius: '10px', background: 'var(--bg-soft-blue)', fontSize: '0.78rem', wordBreak: 'break-all' }}>
          <strong>Device Pairing Token (store privately):</strong>
          <div style={{ marginTop: '4px', fontFamily: 'monospace' }}>{deviceToken}</div>
          <button
            type="button"
            className="btn btn-outline btn-sm"
            style={{ marginTop: '6px' }}
            onClick={() => navigator.clipboard?.writeText(deviceToken)}
          >
            <Copy size={12} /> Copy Token
          </button>
        </div>
      )}

      <div>
        <h4 style={{ margin: '0 0 6px 0', fontSize: '0.92rem' }}>Recent Safety Incidents ({incidents.length})</h4>
        {incidents.length === 0 ? (
          <p style={{ margin: 0, fontSize: '0.84rem', color: 'var(--text-secondary)' }}>No safety incidents recorded.</p>
        ) : (
          <ul style={{ margin: 0, paddingLeft: '18px', fontSize: '0.84rem' }}>
            {incidents.slice(0, 10).map((inc, idx) => (
              <li key={inc.id || idx}>
                <strong>[{inc.category || 'SAFETY'}]</strong> {inc.reason || inc.action_taken || 'Blocked'} — <em>{inc.source || 'guard'}</em>
              </li>
            ))}
          </ul>
        )}
      </div>

      {transparency && (
        <div>
          <h4 style={{ margin: '0 0 6px 0', fontSize: '0.92rem', display: 'flex', alignItems: 'center', gap: '6px' }}>
            <Eye size={15} /> Data Access & AI Usage Transparency Log
          </h4>
          <p style={{ margin: 0, fontSize: '0.82rem', color: 'var(--text-secondary)' }}>
            Audit events: {transparency.audit_events?.length ?? 0} • AI usage entries: {transparency.ai_usage_events?.length ?? 0}
            {' '}(metadata only, no message contents stored).
          </p>
        </div>
      )}
    </section>
  );
}
