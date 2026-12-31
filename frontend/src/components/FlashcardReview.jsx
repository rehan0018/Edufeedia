import React, { useEffect, useState } from 'react';
import { Layers, RotateCcw, CheckCircle2, AlertCircle, Calendar, Sparkles } from 'lucide-react';
import { fetchFlashcardDeck, reviewFlashcard } from '../services/api';
import { t } from '../i18n';
import { SkeletonList } from './Skeleton';

const GRADES = [
  { quality: 1, label: 'Again', desc: 'Forgot it', color: '#ef4444' },
  { quality: 3, label: 'Hard', desc: 'Recalled with effort', color: '#f59e0b' },
  { quality: 4, label: 'Good', desc: 'Recalled well', color: '#3b82f6' },
  { quality: 5, label: 'Easy', desc: 'Instant recall', color: '#10b981' },
];

export default function FlashcardReview({ lang = 'en' }) {
  const [cards, setCards] = useState([]);
  const [index, setIndex] = useState(0);
  const [revealed, setRevealed] = useState(false);
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState('');
  const [lastResult, setLastResult] = useState(null);

  const loadDeck = async () => {
    setLoading(true);
    setError('');
    try {
      const data = await fetchFlashcardDeck();
      const list = Array.isArray(data) ? data : (data?.cards || data?.flashcards || []);
      setCards(list);
      setIndex(0);
      setRevealed(false);
    } catch (err) {
      setError(err.message || 'Unable to load flashcard deck.');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadDeck();
  }, []);

  const current = cards[index];

  // Optimistic card progression with full rollback if the API call fails
  const handleGrade = async (quality) => {
    if (!current || submitting) return;
    const prevCards = cards;
    const prevIndex = index;
    const prevResult = lastResult;
    const cardId = current.id || current.flashcard_id;

    setSubmitting(true);
    setError('');
    setRevealed(false);
    if (index + 1 < cards.length) {
      setIndex(index + 1);
    } else {
      setCards([]);
    }

    try {
      const res = await reviewFlashcard(cardId, quality);
      setLastResult(res);
    } catch (err) {
      // Roll back optimistic state cleanly
      setCards(prevCards);
      setIndex(prevIndex);
      setLastResult(prevResult);
      setRevealed(true);
      setError(err.message || 'Could not record flashcard review. Your card has been restored.');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div style={{ maxWidth: '720px', margin: '0 auto', padding: '24px' }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '20px' }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
          <Layers size={24} color="var(--brand-primary)" />
          <div>
            <h1 style={{ margin: 0, fontSize: '1.45rem', fontWeight: 800 }}>{t('flashcards.title', lang)}</h1>
            <p style={{ margin: 0, fontSize: '0.85rem', color: 'var(--text-secondary)' }}>
              Active recall spaced to strengthen long-term memory.
            </p>
          </div>
        </div>
        <button type="button" className="btn btn-outline btn-sm" onClick={loadDeck}>
          <RotateCcw size={15} /> Refresh Deck
        </button>
      </div>

      {error && (
        <div role="alert" style={{ padding: '12px 16px', borderRadius: '12px', background: 'rgba(239,68,68,0.1)', border: '1px solid #ef4444', color: '#dc2626', marginBottom: '16px', display: 'flex', gap: '8px', alignItems: 'center' }}>
          <AlertCircle size={18} />
          <span>{error}</span>
        </div>
      )}

      {lastResult && (
        <div style={{ padding: '10px 14px', borderRadius: '12px', background: 'rgba(16,185,129,0.1)', border: '1px solid rgba(16,185,129,0.4)', marginBottom: '16px', fontSize: '0.88rem', display: 'flex', alignItems: 'center', gap: '8px' }}>
          <Calendar size={16} color="#10b981" />
          <span>
            Saved! Next review in <strong>{lastResult.interval_days ?? lastResult.new_interval_days ?? 1} day(s)</strong>
            {lastResult.next_review_date ? ` (${lastResult.next_review_date})` : ''}.
          </span>
        </div>
      )}

      {loading ? (
        <SkeletonList count={1} rowHeight="240px" label="Loading due flashcards..." />
      ) : !current ? (
        <div className="glass-panel" style={{ padding: '48px', textAlign: 'center' }}>
          <CheckCircle2 size={44} color="#10b981" style={{ marginBottom: '12px' }} />
          <h2 style={{ margin: '0 0 8px 0' }}>{t('flashcards.empty', lang)}</h2>
          <p style={{ color: 'var(--text-secondary)', marginBottom: '18px' }}>
            Come back tomorrow or review a lesson to unlock new flashcards.
          </p>
          <button type="button" className="btn btn-primary" onClick={loadDeck}>
            <Sparkles size={16} /> Check Again
          </button>
        </div>
      ) : (
        <div className="glass-panel" style={{ padding: '32px' }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: '16px', fontSize: '0.82rem', color: 'var(--text-secondary)', fontWeight: 700 }}>
            <span>{current.subject || 'Subject'} • {current.topic || 'Topic'}</span>
            <span>Card {index + 1} of {cards.length}</span>
          </div>

          <div style={{ minHeight: '140px', display: 'flex', flexDirection: 'column', justifyContent: 'center', textAlign: 'center', padding: '18px', borderRadius: '14px', background: 'var(--bg-soft-blue)', marginBottom: '18px' }}>
            <div style={{ fontSize: '1.2rem', fontWeight: 800, color: 'var(--text-primary)' }}>
              {current.front_text || current.front || current.question}
            </div>
            {current.hint && !revealed && (
              <div style={{ marginTop: '10px', fontSize: '0.86rem', color: 'var(--text-secondary)' }}>
                Hint: {current.hint}
              </div>
            )}
            {revealed && (
              <div style={{ marginTop: '16px', paddingTop: '16px', borderTop: '1px solid var(--border-subtle)', fontSize: '1.05rem', color: 'var(--brand-primary)', fontWeight: 700 }}>
                {current.back_text || current.back || current.answer}
              </div>
            )}
          </div>

          {!revealed ? (
            <button type="button" className="btn btn-primary" onClick={() => setRevealed(true)} style={{ width: '100%', justifyContent: 'center', padding: '12px' }}>
              {t('flashcards.reveal', lang)}
            </button>
          ) : (
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(120px, 1fr))', gap: '10px' }}>
              {GRADES.map((g) => (
                <button
                  key={g.quality}
                  type="button"
                  disabled={submitting}
                  onClick={() => handleGrade(g.quality)}
                  style={{
                    padding: '12px',
                    borderRadius: '12px',
                    border: `1px solid ${g.color}`,
                    background: 'var(--bg-card)',
                    color: g.color,
                    fontWeight: 800,
                    cursor: 'pointer',
                  }}
                >
                  <div>{g.label}</div>
                  <div style={{ fontSize: '0.72rem', fontWeight: 500, color: 'var(--text-secondary)' }}>{g.desc}</div>
                </button>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
