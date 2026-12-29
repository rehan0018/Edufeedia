import React, { useEffect, useState } from 'react';
import { UploadCloud, CheckCircle2, XCircle, AlertCircle, ShieldCheck } from 'lucide-react';
import { submitIngestionUrl, fetchTeacherPendingQueue, reviewStagedContent } from '../services/api';

export default function IngestionReview() {
  const [form, setForm] = useState({
    url: '',
    title: '',
    description: '',
    board: 'CBSE',
    content_type: 'article',
    grade_level: 10,
    age_min: 14,
    age_max: 16,
  });
  const [queue, setQueue] = useState([]);
  const [notesById, setNotesById] = useState({});
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');

  const loadQueue = async () => {
    setLoading(true);
    try {
      const items = await fetchTeacherPendingQueue();
      setQueue(Array.isArray(items) ? items : []);
    } catch (err) {
      setError(err.message || 'Could not load pending ingestion queue.');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadQueue();
  }, []);

  const handleSubmit = async (e) => {
    e.preventDefault();
    setSubmitting(true);
    setError('');
    setMessage('');
    try {
      const res = await submitIngestionUrl({
        ...form,
        grade_level: Number(form.grade_level),
        age_min: Number(form.age_min),
        age_max: Number(form.age_max),
      });
      setMessage(`URL staged as ${res.status || 'PENDING_REVIEW'}. Safety check completed before review.`);
      setForm({ ...form, url: '', title: '', description: '' });
      await loadQueue();
    } catch (err) {
      setError(err.message || 'URL submission rejected.');
    } finally {
      setSubmitting(false);
    }
  };

  const handleReview = async (id, action) => {
    const notes = (notesById[id] || '').trim();
    if (!notes) {
      setError('Please enter moderator review notes before approving or rejecting.');
      return;
    }
    setError('');
    try {
      await reviewStagedContent(id, action, notes);
      setMessage(`Item ${action === 'approve' ? 'approved' : 'rejected'} and audit-logged.`);
      await loadQueue();
    } catch (err) {
      setError(err.message || 'Review action failed.');
    }
  };

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '16px', marginTop: '20px' }}>
      {error && <div role="alert" style={{ padding: '10px 14px', borderRadius: '10px', background: 'rgba(239,68,68,0.1)', border: '1px solid #ef4444', color: '#dc2626', display: 'flex', gap: '8px' }}><AlertCircle size={18} /> <span>{error}</span></div>}
      {message && <div style={{ padding: '10px 14px', borderRadius: '10px', background: 'rgba(16,185,129,0.1)', border: '1px solid #10b981', color: '#059669', display: 'flex', gap: '8px' }}><CheckCircle2 size={18} /> <span>{message}</span></div>}

      <section className="glass-panel" style={{ padding: '20px' }}>
        <h3 style={{ margin: '0 0 10px 0', display: 'flex', alignItems: 'center', gap: '8px' }}><UploadCloud size={18} /> Submit Curriculum URL for Safe Ingestion</h3>
        <form onSubmit={handleSubmit} style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(190px, 1fr))', gap: '10px' }}>
          <input type="url" required placeholder="https://www.khanacademy.org/..." value={form.url} onChange={(e) => setForm({ ...form, url: e.target.value })} style={{ padding: '9px', borderRadius: '8px', border: '1px solid var(--border-subtle)', background: 'var(--bg-main)' }} />
          <input type="text" placeholder="Title (optional)" value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} style={{ padding: '9px', borderRadius: '8px', border: '1px solid var(--border-subtle)', background: 'var(--bg-main)' }} />
          <input type="text" placeholder="Short description" value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} style={{ padding: '9px', borderRadius: '8px', border: '1px solid var(--border-subtle)', background: 'var(--bg-main)' }} />
          <input type="number" min={1} max={12} title="Grade" value={form.grade_level} onChange={(e) => setForm({ ...form, grade_level: e.target.value })} style={{ padding: '9px', borderRadius: '8px', border: '1px solid var(--border-subtle)', background: 'var(--bg-main)' }} />
          <input type="number" min={3} max={18} title="Min age" value={form.age_min} onChange={(e) => setForm({ ...form, age_min: e.target.value })} style={{ padding: '9px', borderRadius: '8px', border: '1px solid var(--border-subtle)', background: 'var(--bg-main)' }} />
          <input type="number" min={3} max={18} title="Max age" value={form.age_max} onChange={(e) => setForm({ ...form, age_max: e.target.value })} style={{ padding: '9px', borderRadius: '8px', border: '1px solid var(--border-subtle)', background: 'var(--bg-main)' }} />
          <button type="submit" disabled={submitting} className="btn btn-primary btn-sm">{submitting ? 'Scanning...' : 'Submit & Scan'}</button>
        </form>
      </section>

      <section className="glass-panel" style={{ padding: '20px' }}>
        <h3 style={{ margin: '0 0 12px 0', display: 'flex', alignItems: 'center', gap: '8px' }}><ShieldCheck size={18} /> Pending Safety Review ({queue.length})</h3>
        {loading ? <p>Loading queue...</p> : queue.length === 0 ? <p style={{ color: 'var(--text-secondary)' }}>No items awaiting review.</p> : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: '12px' }}>
            {queue.map((item) => (
              <div key={item.id} style={{ padding: '14px', borderRadius: '12px', border: '1px solid var(--border-subtle)', background: 'var(--bg-main)' }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', flexWrap: 'wrap', gap: '8px' }}>
                  <strong>{item.title}</strong>
                  <span style={{ fontSize: '0.78rem', fontWeight: 700, color: 'var(--brand-primary)' }}>
                    Safety: {item.safety_score ?? 'N/A'} • Age {item.age_min ?? '?'}-{item.age_max ?? '?'} • Grade {item.grade_level}
                  </span>
                </div>
                <div style={{ fontSize: '0.82rem', color: 'var(--text-secondary)', margin: '4px 0' }}>{item.source_url}</div>
                {item.safety_labels && (
                  <pre style={{ fontSize: '0.72rem', background: 'var(--bg-soft-blue)', padding: '8px', borderRadius: '8px', overflowX: 'auto', margin: '6px 0' }}>
                    {JSON.stringify(item.safety_labels, null, 2)}
                  </pre>
                )}
                <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap', marginTop: '8px' }}>
                  <input
                    type="text"
                    placeholder="Required moderator notes..."
                    value={notesById[item.id] || ''}
                    onChange={(e) => setNotesById({ ...notesById, [item.id]: e.target.value })}
                    style={{ flex: 1, minWidth: '200px', padding: '8px', borderRadius: '8px', border: '1px solid var(--border-subtle)', background: 'var(--bg-card)' }}
                  />
                  <button type="button" className="btn btn-primary btn-sm" onClick={() => handleReview(item.id, 'approve')}><CheckCircle2 size={14} /> Approve</button>
                  <button type="button" className="btn btn-outline btn-sm" onClick={() => handleReview(item.id, 'reject')} style={{ color: '#dc2626', borderColor: '#dc2626' }}><XCircle size={14} /> Reject</button>
                </div>
              </div>
            ))}
          </div>
        )}
      </section>
    </div>
  );
}
