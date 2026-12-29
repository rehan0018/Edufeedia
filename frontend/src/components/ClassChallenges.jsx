import React, { useState, useEffect } from 'react';
import { Trophy, Flame, TrendingUp, Users, Target, ShieldCheck, Sparkles, Award, ArrowUpRight } from 'lucide-react';
import { fetchWeeklyChallenge, fetchClassLeaderboard, fetchMyPersonalGrowth } from '../services/api';
import { SkeletonBlock, SkeletonList } from './Skeleton';
import StateMessage from './StateMessage';

export default function ClassChallenges() {
  const [challenge, setChallenge] = useState(null);
  const [leaderboard, setLeaderboard] = useState([]);
  const [growth, setGrowth] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  const loadChallengeData = async () => {
    setLoading(true);
    setError('');
    try {
      const [chalData, lbData, growthData] = await Promise.all([
        fetchWeeklyChallenge(),
        fetchClassLeaderboard(),
        fetchMyPersonalGrowth().catch(() => null)
      ]);
      setChallenge(chalData);
      setLeaderboard(lbData);
      setGrowth(growthData);
    } catch (err) {
      setError('Unable to load class challenge statistics at this moment.');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadChallengeData();
  }, []);

  if (loading) {
    return (
      <div style={{ maxWidth: '1000px', margin: '0 auto', padding: '24px 16px' }}>
        <SkeletonBlock width="42%" height="32px" style={{ marginBottom: '10px' }} />
        <SkeletonBlock width="65%" height="16px" style={{ marginBottom: '24px' }} />
        <SkeletonList count={3} rowHeight="120px" label="Loading Class Challenge Leaderboard..." />
      </div>
    );
  }

  const maxLeaderboardXp = leaderboard.length > 0 ? Math.max(...leaderboard.map(c => c.total_xp), 1000) : 1000;

  return (
    <div style={{ maxWidth: '1000px', margin: '0 auto', padding: '24px 16px' }}>
      {/* Page Header */}
      <div style={{ marginBottom: '24px' }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: '10px', marginBottom: '8px' }}>
          <Trophy size={28} color="var(--accent-yellow)" />
          <h1 style={{ fontSize: '1.8rem', fontWeight: 800 }}>Inter-Class Academic Challenges</h1>
        </div>
        <p style={{ color: 'var(--text-secondary)', fontSize: '0.95rem' }}>
          Learn and compete collaboratively with your class team! Individual effort boosts your collective class standing.
        </p>
      </div>

      {error && (
        <div style={{ marginBottom: '24px' }}>
          <StateMessage
            variant="error"
            title="Could not load class challenges"
            description={error}
            actionLabel="Retry"
            onAction={loadChallengeData}
          />
        </div>
      )}

      {/* Active Weekly Challenge Banner */}
      {challenge && (
        <div className="glass-panel" style={{
          padding: '24px',
          marginBottom: '28px',
          background: 'var(--bg-soft-blue)',
          border: '1px solid var(--border-subtle)'
        }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', flexWrap: 'wrap', gap: '16px' }}>
            <div>
              <div style={{ display: 'flex', alignItems: 'center', gap: '8px', marginBottom: '8px' }}>
                <span style={{
                  padding: '4px 10px',
                  borderRadius: '12px',
                  background: 'var(--accent-yellow)',
                  color: 'var(--text-primary)',
                  fontSize: '0.75rem',
                  fontWeight: 800,
                  textTransform: 'uppercase'
                }}>
                  🏆 Active Sprint
                </span>
                <span style={{ fontSize: '0.85rem', color: 'var(--text-secondary)' }}>
                  Ends in {challenge.days_remaining} {challenge.days_remaining === 1 ? 'day' : 'days'}
                </span>
              </div>

              <h2 style={{ fontSize: '1.4rem', fontWeight: 800, marginBottom: '6px' }}>
                {challenge.title}
              </h2>
              <p style={{ color: 'var(--text-secondary)', fontSize: '0.92rem', maxWidth: '640px', lineHeight: 1.5, marginBottom: '12px' }}>
                {challenge.description}
              </p>

              <div style={{ display: 'flex', gap: '16px', fontSize: '0.86rem', color: 'var(--text-muted)' }}>
                <span>🎯 <strong>Subject:</strong> {challenge.subject_focus}</span>
                <span>📚 <strong>Focus Topic:</strong> {challenge.core_topic}</span>
              </div>
            </div>

            <div style={{
              padding: '16px 20px',
              borderRadius: 'var(--radius-md)',
              background: 'var(--bg-card)',
              border: '1px solid var(--border-subtle)',
              textAlign: 'center',
              minWidth: '160px'
            }}>
              <div style={{ fontSize: '0.78rem', color: 'var(--text-muted)', marginBottom: '4px', textTransform: 'uppercase' }}>
                Cohort Target
              </div>
              <div style={{ fontSize: '1.4rem', fontWeight: 800, color: 'var(--brand-primary)' }}>
                {challenge.target_xp} XP
              </div>
            </div>
          </div>
        </div>
      )}

      {/* Main Grid: Leaderboard + Personal Growth */}
      <div style={{ display: 'grid', gridTemplateColumns: '1.2fr 0.8fr', gap: '24px' }}>
        {/* Class Leaderboard */}
        <div className="glass-panel" style={{ padding: '24px' }}>
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: '16px' }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
              <Users size={20} color="var(--brand-primary)" />
              <h2 style={{ fontSize: '1.2rem', fontWeight: 700 }}>Class Standings</h2>
            </div>
            <span style={{ fontSize: '0.8rem', color: 'var(--text-muted)' }}>Live Aggregation</span>
          </div>

          <div style={{ display: 'flex', flexDirection: 'column', gap: '12px' }}>
            {leaderboard.map((cls) => {
              const percentage = Math.min(100, Math.round((cls.total_xp / maxLeaderboardXp) * 100));
              return (
                <div
                  key={cls.class_id}
                  style={{
                    padding: '16px',
                    borderRadius: 'var(--radius-md)',
                    background: cls.is_my_class ? 'var(--bg-soft-blue)' : 'var(--bg-card)',
                    border: cls.is_my_class ? '1px solid var(--brand-primary)' : '1px solid var(--border-subtle)',
                    position: 'relative'
                  }}
                >
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '8px' }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
                      <span style={{
                        width: '26px',
                        height: '26px',
                        borderRadius: '50%',
                        background: cls.rank === 1 ? 'var(--accent-yellow)' : (cls.rank === 2 ? 'var(--text-secondary)' : 'var(--bg-soft-blue)'),
                        color: 'var(--text-primary)',
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'center',
                        fontSize: '0.82rem',
                        fontWeight: 800
                      }}>
                        #{cls.rank}
                      </span>
                      <strong style={{ fontSize: '1.05rem', color: 'var(--text-primary)' }}>{cls.class_name}</strong>
                      {cls.is_my_class && (
                        <span style={{
                          fontSize: '0.7rem',
                          fontWeight: 700,
                          padding: '2px 8px',
                          borderRadius: '10px',
                          background: 'var(--brand-primary)',
                          color: '#FFFFFF'
                        }}>
                          YOUR CLASS
                        </span>
                      )}
                    </div>

                    <div style={{ textAlign: 'right' }}>
                      <span style={{ fontSize: '1.15rem', fontWeight: 800, color: 'var(--brand-primary)' }}>
                        {cls.total_xp}
                      </span>
                      <span style={{ fontSize: '0.8rem', color: 'var(--text-muted)', marginLeft: '4px' }}>XP</span>
                    </div>
                  </div>

                  {/* Progress Bar */}
                  <div style={{
                    height: '10px',
                    borderRadius: '5px',
                    background: 'var(--border-subtle)',
                    overflow: 'hidden',
                    marginBottom: '8px'
                  }}>
                    <div style={{
                      height: '100%',
                      width: `${percentage}%`,
                      background: cls.is_my_class ? 'var(--gradient-hero)' : 'var(--brand-dark)',
                      borderRadius: '5px',
                      transition: 'width 0.6s ease'
                    }} />
                  </div>

                  <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '0.78rem', color: 'var(--text-muted)' }}>
                    <span>👥 {cls.student_count} Active Students</span>
                    <span>⭐ {cls.average_accuracy}% Average Accuracy</span>
                  </div>
                </div>
              );
            })}
          </div>
        </div>

        {/* Private Personal Growth (Under-18 Safe) */}
        <div className="glass-panel" style={{ padding: '24px', display: 'flex', flexDirection: 'column', justifyContent: 'space-between' }}>
          <div>
            <div style={{ display: 'flex', alignItems: 'center', gap: '8px', marginBottom: '16px' }}>
              <TrendingUp size={20} color="var(--accent-mint)" />
              <h2 style={{ fontSize: '1.2rem', fontWeight: 700 }}>Private Growth Tracker</h2>
            </div>

            <p style={{ color: 'var(--text-secondary)', fontSize: '0.88rem', marginBottom: '20px', lineHeight: 1.5 }}>
              Edufeedia prioritizes <strong>individual improvement over popularity</strong>. Your detailed progress is private to you and your guardian.
            </p>

            {growth ? (
              <div style={{ display: 'flex', flexDirection: 'column', gap: '16px' }}>
                {/* Growth Pill */}
                <div style={{
                  padding: '16px',
                  borderRadius: 'var(--radius-md)',
                  background: 'rgba(52, 191, 163, 0.15)',
                  border: '1px solid var(--accent-mint)',
                  display: 'flex',
                  alignItems: 'center',
                  gap: '12px'
                }}>
                  <Sparkles size={24} color="var(--accent-mint)" />
                  <div>
                    <div style={{ fontSize: '1.1rem', fontWeight: 800, color: 'var(--accent-mint)' }}>
                      +{growth.monthly_improvement_percentage}% Monthly Growth
                    </div>
                    <div style={{ fontSize: '0.82rem', color: 'var(--text-secondary)' }}>
                      {growth.growth_statement}
                    </div>
                  </div>
                </div>

                {/* Metric Cards */}
                <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '12px' }}>
                  <div style={{
                    padding: '14px',
                    borderRadius: 'var(--radius-md)',
                    background: 'var(--bg-soft-blue)',
                    border: '1px solid var(--border-subtle)',
                    textAlign: 'center'
                  }}>
                    <div style={{ fontSize: '0.78rem', color: 'var(--text-muted)', marginBottom: '4px' }}>My Quiz Accuracy</div>
                    <div style={{ fontSize: '1.3rem', fontWeight: 800, color: 'var(--brand-primary)' }}>
                      {growth.average_accuracy}%
                    </div>
                  </div>

                  <div style={{
                    padding: '14px',
                    borderRadius: 'var(--radius-md)',
                    background: 'var(--bg-soft-blue)',
                    border: '1px solid var(--border-subtle)',
                    textAlign: 'center'
                  }}>
                    <div style={{ fontSize: '0.78rem', color: 'var(--text-muted)', marginBottom: '4px' }}>Class XP Contribution</div>
                    <div style={{ fontSize: '1.3rem', fontWeight: 800, color: 'var(--accent-yellow)' }}>
                      {growth.current_xp} XP
                    </div>
                  </div>
                </div>

                <div style={{
                  padding: '14px',
                  borderRadius: 'var(--radius-md)',
                  background: 'var(--bg-soft-blue)',
                  border: '1px solid var(--border-subtle)',
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between'
                }}>
                  <span style={{ fontSize: '0.85rem', color: 'var(--text-secondary)' }}>Active Streak</span>
                  <span style={{ display: 'flex', alignItems: 'center', gap: '4px', fontWeight: 700, color: 'var(--accent-coral)' }}>
                    <Flame size={16} color="var(--accent-coral)" /> {growth.streak_days} Days Streak
                  </span>
                </div>
              </div>
            ) : (
              <p style={{ color: 'var(--text-muted)', fontSize: '0.85rem' }}>
                Complete quizzes to populate your personal growth trajectory.
              </p>
            )}
          </div>

          <div style={{
            marginTop: '24px',
            padding: '12px 16px',
            borderRadius: 'var(--radius-md)',
            background: 'var(--bg-soft-blue)',
            border: '1px solid var(--border-subtle)',
            display: 'flex',
            alignItems: 'center',
            gap: '8px',
            fontSize: '0.8rem',
            color: 'var(--text-muted)'
          }}>
            <ShieldCheck size={16} color="var(--accent-mint)" />
            <span>Aligned with DPDP & COPPA principles: Student data is protected and never ranked publicly.</span>
          </div>
        </div>
      </div>
    </div>
  );
}
