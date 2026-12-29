import React, { useEffect, useState } from 'react';
import { Building2, UserPlus, Download, Trash2, AlertCircle, CheckCircle2, Users, ShieldCheck } from 'lucide-react';
import {
  fetchAdminRecords,
  fetchAdminInvitations,
  inviteTeacher,
  revokeInvitation,
  fetchAdminSchools,
  createSchool,
  fetchAdminClasses,
  createSchoolClass,
  fetchModerationStats,
  fetchAdminExportJson,
  downloadAdminExcel,
} from '../services/api';
import { t } from '../i18n';

export default function AdminConsole({ user, lang = 'en' }) {
  const [records, setRecords] = useState(null);
  const [invitations, setInvitations] = useState([]);
  const [schools, setSchools] = useState([]);
  const [classes, setClasses] = useState([]);
  const [modStats, setModStats] = useState(null);
  const [inviteForm, setInviteForm] = useState({ email: '', first_name: '', last_name: '', school_id: '' });
  const [schoolForm, setSchoolForm] = useState({ name: '', domain: '', address: '' });
  const [classForm, setClassForm] = useState({ grade_level: 10, section_name: 'A', academic_year: '2026-2027', school_id: '' });
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const [loading, setLoading] = useState(true);

  const isPlatformAdmin = user?.role === 'admin' || user?.role === 'super_admin';

  const loadAll = async () => {
    setLoading(true);
    setError('');
    try {
      const [rec, inv, sch, cls, stats] = await Promise.all([
        fetchAdminRecords().catch(() => null),
        fetchAdminInvitations().catch(() => []),
        fetchAdminSchools().catch(() => []),
        fetchAdminClasses().catch(() => []),
        fetchModerationStats().catch(() => null),
      ]);
      setRecords(rec);
      setInvitations(inv || []);
      setSchools(sch || []);
      setClasses(cls || []);
      setModStats(stats);
    } catch (err) {
      setError(err.message || 'Unable to load admin console.');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadAll();
  }, []);

  const handleInviteTeacher = async (e) => {
    e.preventDefault();
    setError('');
    setMessage('');
    try {
      const payload = { ...inviteForm };
      if (!isPlatformAdmin || !payload.school_id) delete payload.school_id;
      await inviteTeacher(payload);
      setMessage(`Invitation sent to ${inviteForm.email}`);
      setInviteForm({ email: '', first_name: '', last_name: '', school_id: '' });
      await loadAll();
    } catch (err) {
      setError(err.message || 'Failed to invite teacher.');
    }
  };

  const handleRevoke = async (id) => {
    setError('');
    try {
      await revokeInvitation(id);
      setMessage('Invitation revoked.');
      await loadAll();
    } catch (err) {
      setError(err.message || 'Failed to revoke invitation.');
    }
  };

  const handleCreateSchool = async (e) => {
    e.preventDefault();
    setError('');
    try {
      await createSchool(schoolForm);
      setMessage('School created.');
      setSchoolForm({ name: '', domain: '', address: '' });
      await loadAll();
    } catch (err) {
      setError(err.message || 'Failed to create school.');
    }
  };

  const handleCreateClass = async (e) => {
    e.preventDefault();
    setError('');
    try {
      const payload = { ...classForm, grade_level: Number(classForm.grade_level) };
      if (!isPlatformAdmin || !payload.school_id) delete payload.school_id;
      await createSchoolClass(payload);
      setMessage('Class created.');
      await loadAll();
    } catch (err) {
      setError(err.message || 'Failed to create class.');
    }
  };

  const handleExportJson = async (kind) => {
    setError('');
    try {
      const data = await fetchAdminExportJson(kind);
      const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `edufeedia_${kind}_export.json`;
      a.click();
      URL.revokeObjectURL(url);
    } catch (err) {
      setError(err.message || `Export of ${kind} failed.`);
    }
  };

  return (
    <div style={{ maxWidth: '1100px', margin: '0 auto', padding: '24px', display: 'flex', flexDirection: 'column', gap: '18px' }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: '10px' }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
          <Building2 size={26} color="var(--brand-primary)" />
          <div>
            <h1 style={{ margin: 0, fontSize: '1.45rem', fontWeight: 800 }}>{t('admin.title', lang)}</h1>
            <p style={{ margin: 0, fontSize: '0.85rem', color: 'var(--text-secondary)' }}>
              {isPlatformAdmin ? 'Platform-wide school management & exports' : 'Tenant-scoped directory, invitations & reports'}
            </p>
          </div>
        </div>
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: '8px' }}>
          <button type="button" className="btn btn-outline btn-sm" onClick={() => handleExportJson('students')}>
            <Download size={14} /> Students JSON
          </button>
          <button type="button" className="btn btn-outline btn-sm" onClick={() => handleExportJson('learning')}>
            <Download size={14} /> Learning JSON
          </button>
          <button type="button" className="btn btn-primary btn-sm" onClick={() => downloadAdminExcel().catch((e) => setError(e.message))}>
            <Download size={14} /> Excel Report
          </button>
        </div>
      </div>

      {error && (
        <div role="alert" style={{ padding: '10px 14px', borderRadius: '10px', background: 'rgba(239,68,68,0.1)', border: '1px solid #ef4444', color: '#dc2626', display: 'flex', gap: '8px' }}>
          <AlertCircle size={18} /> <span>{error}</span>
        </div>
      )}
      {message && (
        <div style={{ padding: '10px 14px', borderRadius: '10px', background: 'rgba(16,185,129,0.1)', border: '1px solid #10b981', color: '#059669', display: 'flex', gap: '8px' }}>
          <CheckCircle2 size={18} /> <span>{message}</span>
        </div>
      )}

      {loading ? (
        <div className="glass-panel" style={{ padding: '32px', textAlign: 'center' }}>Loading admin data...</div>
      ) : (
        <>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(170px, 1fr))', gap: '12px' }}>
            <div className="glass-panel" style={{ padding: '16px' }}><strong>Users</strong><div style={{ fontSize: '1.5rem', fontWeight: 800 }}>{records?.stats?.total_users ?? 0}</div></div>
            <div className="glass-panel" style={{ padding: '16px' }}><strong>Students</strong><div style={{ fontSize: '1.5rem', fontWeight: 800 }}>{records?.stats?.total_students ?? 0}</div></div>
            <div className="glass-panel" style={{ padding: '16px' }}><strong>Classes</strong><div style={{ fontSize: '1.5rem', fontWeight: 800 }}>{classes.length}</div></div>
            <div className="glass-panel" style={{ padding: '16px' }}><strong>Pending Mod</strong><div style={{ fontSize: '1.5rem', fontWeight: 800 }}>{modStats?.pending_count ?? 0}</div></div>
            <div className="glass-panel" style={{ padding: '16px' }}><strong>Avg Turnaround</strong><div style={{ fontSize: '1.2rem', fontWeight: 800 }}>{modStats?.median_turnaround_hours ?? 0}h</div></div>
          </div>

          <section className="glass-panel" style={{ padding: '20px' }}>
            <h2 style={{ margin: '0 0 12px 0', fontSize: '1.1rem', display: 'flex', alignItems: 'center', gap: '8px' }}>
              <UserPlus size={18} /> Invite Teacher
            </h2>
            <form onSubmit={handleInviteTeacher} style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(180px, 1fr))', gap: '10px', marginBottom: '16px' }}>
              <input type="email" required placeholder="teacher@school.edu" value={inviteForm.email} onChange={(e) => setInviteForm({ ...inviteForm, email: e.target.value })} style={{ padding: '9px', borderRadius: '8px', border: '1px solid var(--border-subtle)', background: 'var(--bg-main)' }} />
              <input type="text" required placeholder="First name" value={inviteForm.first_name} onChange={(e) => setInviteForm({ ...inviteForm, first_name: e.target.value })} style={{ padding: '9px', borderRadius: '8px', border: '1px solid var(--border-subtle)', background: 'var(--bg-main)' }} />
              <input type="text" required placeholder="Last name" value={inviteForm.last_name} onChange={(e) => setInviteForm({ ...inviteForm, last_name: e.target.value })} style={{ padding: '9px', borderRadius: '8px', border: '1px solid var(--border-subtle)', background: 'var(--bg-main)' }} />
              {isPlatformAdmin && (
                <select required value={inviteForm.school_id} onChange={(e) => setInviteForm({ ...inviteForm, school_id: e.target.value })} style={{ padding: '9px', borderRadius: '8px', border: '1px solid var(--border-subtle)', background: 'var(--bg-main)' }}>
                  <option value="">Select school...</option>
                  {schools.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
                </select>
              )}
              <button type="submit" className="btn btn-primary btn-sm" style={{ justifyContent: 'center' }}>Send Invite</button>
            </form>

            <div style={{ overflowX: 'auto' }}>
              <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: '0.86rem' }}>
                <thead><tr style={{ textAlign: 'left', borderBottom: '1px solid var(--border-subtle)' }}><th>Email</th><th>Role</th><th>Status</th><th>Expires</th><th /></tr></thead>
                <tbody>
                  {invitations.map((inv) => (
                    <tr key={inv.id} style={{ borderBottom: '1px solid var(--border-subtle)' }}>
                      <td style={{ padding: '8px 4px' }}>{inv.email}</td>
                      <td>{inv.role}</td>
                      <td>{inv.status}</td>
                      <td>{inv.expires_at ? inv.expires_at.slice(0, 10) : '-'}</td>
                      <td style={{ textAlign: 'right' }}>
                        {inv.status === 'PENDING' && (
                          <button type="button" className="btn btn-outline btn-sm" onClick={() => handleRevoke(inv.id)}><Trash2 size={13} /> Revoke</button>
                        )}
                      </td>
                    </tr>
                  ))}
                  {invitations.length === 0 && <tr><td colSpan={5} style={{ padding: '10px', color: 'var(--text-secondary)' }}>No invitations found.</td></tr>}
                </tbody>
              </table>
            </div>
          </section>

          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(300px, 1fr))', gap: '16px' }}>
            <section className="glass-panel" style={{ padding: '20px' }}>
              <h2 style={{ margin: '0 0 12px 0', fontSize: '1.05rem', display: 'flex', alignItems: 'center', gap: '8px' }}><Users size={18} /> Classes</h2>
              <form onSubmit={handleCreateClass} style={{ display: 'flex', flexWrap: 'wrap', gap: '8px', marginBottom: '12px' }}>
                <input type="number" min={1} max={12} value={classForm.grade_level} onChange={(e) => setClassForm({ ...classForm, grade_level: e.target.value })} style={{ width: '75px', padding: '8px', borderRadius: '8px', border: '1px solid var(--border-subtle)', background: 'var(--bg-main)' }} />
                <input type="text" maxLength={8} placeholder="Sec" value={classForm.section_name} onChange={(e) => setClassForm({ ...classForm, section_name: e.target.value })} style={{ width: '70px', padding: '8px', borderRadius: '8px', border: '1px solid var(--border-subtle)', background: 'var(--bg-main)' }} />
                {isPlatformAdmin && (
                  <select required value={classForm.school_id} onChange={(e) => setClassForm({ ...classForm, school_id: e.target.value })} style={{ padding: '8px', borderRadius: '8px', border: '1px solid var(--border-subtle)', background: 'var(--bg-main)' }}>
                    <option value="">School...</option>
                    {schools.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
                  </select>
                )}
                <button type="submit" className="btn btn-primary btn-sm">Add Class</button>
              </form>
              <ul style={{ margin: 0, paddingLeft: '18px', fontSize: '0.88rem' }}>
                {classes.map((c) => <li key={c.id}>Grade {c.grade_level}-{c.section_name} ({c.academic_year})</li>)}
              </ul>
            </section>

            {isPlatformAdmin && (
              <section className="glass-panel" style={{ padding: '20px' }}>
                <h2 style={{ margin: '0 0 12px 0', fontSize: '1.05rem', display: 'flex', alignItems: 'center', gap: '8px' }}><ShieldCheck size={18} /> Schools (Platform Admin)</h2>
                <form onSubmit={handleCreateSchool} style={{ display: 'flex', flexDirection: 'column', gap: '8px', marginBottom: '12px' }}>
                  <input type="text" required placeholder="School name" value={schoolForm.name} onChange={(e) => setSchoolForm({ ...schoolForm, name: e.target.value })} style={{ padding: '8px', borderRadius: '8px', border: '1px solid var(--border-subtle)', background: 'var(--bg-main)' }} />
                  <input type="text" required placeholder="school.edu" value={schoolForm.domain} onChange={(e) => setSchoolForm({ ...schoolForm, domain: e.target.value })} style={{ padding: '8px', borderRadius: '8px', border: '1px solid var(--border-subtle)', background: 'var(--bg-main)' }} />
                  <button type="submit" className="btn btn-primary btn-sm" style={{ alignSelf: 'flex-start' }}>Create School</button>
                </form>
                <ul style={{ margin: 0, paddingLeft: '18px', fontSize: '0.88rem' }}>
                  {schools.map((s) => <li key={s.id}><strong>{s.name}</strong> ({s.domain})</li>)}
                </ul>
              </section>
            )}
          </div>
        </>
      )}
    </div>
  );
}
