import React, { useState, useEffect, useRef, lazy, Suspense } from 'react';
import Navbar from './components/Navbar';
import AuthScreen from './components/AuthScreen';
import ParentGateModal from './components/ParentGateModal';
import BedtimeCurfewScreen from './components/BedtimeCurfewScreen';
import ActivateInvite from './components/ActivateInvite';
import {
  getSession,
  clearAuthSession,
  tryRefreshAccessToken,
  apiLogout,
  enterKidsMode,
  fetchDailyPlanFeed,
  fetchStudentScreenTimeStatus,
  sendStudentHeartbeat,
} from './services/api';
import { getPreferredLanguage } from './i18n';

// Route/role-level code splitting (H.3 / P2-2)
const DailyPlanFeed = lazy(() => import('./components/DailyPlanFeed'));
const ContentPlayerModal = lazy(() => import('./components/ContentPlayerModal'));
const QuizModal = lazy(() => import('./components/QuizModal'));
const SocraticTutorChat = lazy(() => import('./components/SocraticTutorChat'));
const MasteryDashboard = lazy(() => import('./components/MasteryDashboard'));
const TeacherDashboard = lazy(() => import('./components/TeacherDashboard'));
const ParentDashboard = lazy(() => import('./components/ParentDashboard'));
const ExploreCatalog = lazy(() => import('./components/ExploreCatalog'));
const ClassChallenges = lazy(() => import('./components/ClassChallenges'));
const KidsDashboard = lazy(() => import('./components/KidsDashboard'));
const LearningNavigator = lazy(() => import('./components/LearningNavigator'));
const FlashcardReview = lazy(() => import('./components/FlashcardReview'));
const PrivacyCenter = lazy(() => import('./components/PrivacyCenter'));
const AdminConsole = lazy(() => import('./components/AdminConsole'));

const VALID_TABS = [
  'feed', 'explore', 'navigator', 'flashcards', 'tutor',
  'challenges', 'mastery', 'privacy', 'teacher', 'parent', 'admin',
];

const TAB_TITLES = {
  feed: "Today's Plan",
  explore: 'Explore Catalog',
  navigator: 'Learning Navigator',
  flashcards: 'Flashcard Review',
  tutor: 'AI Socratic Tutor',
  challenges: 'Class Challenges',
  mastery: 'Mastery Dashboard',
  privacy: 'Privacy & Consent Center',
  teacher: 'Teacher Dashboard',
  parent: 'Parent Hub',
  admin: 'Admin Console',
};

function ViewFallback() {
  return <div style={{ padding: '48px', textAlign: 'center', color: 'var(--text-secondary)' }}>Loading view...</div>;
}

export default function App() {
  // Deep-linked emailed flows (/activate?token=... or /reset-password?token=...) (C23/D1)
  const [authDeepLink, setAuthDeepLink] = useState(() => {
    if (typeof window === 'undefined') return null;
    const path = window.location.pathname.toLowerCase();
    const params = new URLSearchParams(window.location.search);
    const token = params.get('token') || '';
    if (path.includes('/activate')) return { mode: 'activate', token };
    if (path.includes('/reset-password')) return { mode: 'reset', token };
    return null;
  });

  const [session, setSession] = useState(() => getSession());
  const [authReady, setAuthReady] = useState(() => {
    const s = getSession();
    return Boolean(s.token || !s.user);
  });
  const [theme, setTheme] = useState(() => localStorage.getItem('edufeedia_theme') || 'light');

  const [experienceMode, setExperienceMode] = useState(() => {
    const s = getSession();
    if (s.role === 'teacher' || s.role === 'school_admin') return 'teacher';
    if (s.role === 'admin' || s.role === 'super_admin') return 'admin';
    if (s.role === 'parent') return 'parent';
    return 'student';
  });

  const [activeChild, setActiveChild] = useState(null);
  const [parentGateOpen, setParentGateOpen] = useState(false);
  const [pendingTargetMode, setPendingTargetMode] = useState('parent');
  const [sessionExpiredNotice, setSessionExpiredNotice] = useState('');

  const [currentTab, setCurrentTab] = useState(() => {
    if (typeof window !== 'undefined') {
      const hash = window.location.hash.replace('#', '');
      if (VALID_TABS.includes(hash)) return hash;
      const params = new URLSearchParams(window.location.search);
      const queryTab = params.get('tab');
      if (queryTab && VALID_TABS.includes(queryTab)) return queryTab;
    }
    const r = getSession().role;
    if (r === 'admin' || r === 'super_admin') return 'admin';
    if (r === 'teacher' || r === 'school_admin') return 'teacher';
    if (r === 'parent') return 'parent';
    return 'feed';
  });

  const [dailyPlan, setDailyPlan] = useState(null);
  const [loadingFeed, setLoadingFeed] = useState(false);
  const [feedError, setFeedError] = useState('');
  const [activeLesson, setActiveLesson] = useState(null);
  const [selectedLessonId, setSelectedLessonId] = useState(null);
  const [quizModalOpen, setQuizModalOpen] = useState(false);
  const [quizLessonTarget, setQuizLessonTarget] = useState(null);
  const [tutorFocusTopic, setTutorFocusTopic] = useState("Newton's Laws");
  const [studentScreenTimeStatus, setStudentScreenTimeStatus] = useState(null);
  const [routeAnnouncement, setRouteAnnouncement] = useState('');
  const mainContentRef = useRef(null);

  const userLang = getPreferredLanguage(session.user);

  useEffect(() => {
    const handleSessionExpired = (event) => {
      const msg = event?.detail?.message || 'Your session has expired. Please sign in again.';
      clearAuthSession();
      setSession({ user: null, role: 'student', token: '' });
      setActiveLesson(null);
      setQuizModalOpen(false);
      setParentGateOpen(false);
      setSessionExpiredNotice(msg);
    };
    window.addEventListener('auth_session_expired', handleSessionExpired);
    return () => window.removeEventListener('auth_session_expired', handleSessionExpired);
  }, []);

  useEffect(() => {
    const handleHashChange = () => {
      const hash = window.location.hash.replace('#', '');
      if (VALID_TABS.includes(hash)) setCurrentTab(hash);
    };
    window.addEventListener('hashchange', handleHashChange);
    return () => window.removeEventListener('hashchange', handleHashChange);
  }, []);

  useEffect(() => {
    document.documentElement.setAttribute('data-theme', theme);
    localStorage.setItem('edufeedia_theme', theme);
  }, [theme]);

  // Accessible screen title updates, polite live-region announcement, and focus shift on tab change
  useEffect(() => {
    if (!session.user) {
      document.title = 'Sign In — Edufeedia';
      return;
    }
    const label = experienceMode === 'kids' ? 'Kids Mode' : (TAB_TITLES[currentTab] || 'Learning Platform');
    document.title = `${label} — Edufeedia`;
    setRouteAnnouncement(`Navigated to ${label}`);
    requestAnimationFrame(() => {
      mainContentRef.current?.focus({ preventScroll: true });
    });
  }, [currentTab, experienceMode, session.user]);

  // Silently restore in-memory access token via HttpOnly refresh cookie on reload
  useEffect(() => {
    if (authReady) return;
    let active = true;
    tryRefreshAccessToken()
      .then((ok) => {
        if (!active) return;
        if (ok) {
          setSession(getSession());
        } else {
          clearAuthSession();
          setSession({ user: null, role: 'student', token: '' });
        }
      })
      .finally(() => {
        if (active) setAuthReady(true);
      });
    return () => { active = false; };
  }, [authReady]);

  useEffect(() => {
    if (authReady && session.user && session.user.role === 'student' && experienceMode === 'student') {
      loadFeed();
    }
  }, [authReady, session.user, experienceMode]);

  useEffect(() => {
    if (!authReady || !session.user || session.user.role !== 'student' || experienceMode !== 'student') return;
    fetchStudentScreenTimeStatus().then((st) => setStudentScreenTimeStatus(st)).catch(() => {});

    let lastActiveAt = Date.now();
    const onAct = () => { lastActiveAt = Date.now(); };
    const evts = ['mousemove', 'keydown', 'touchstart', 'scroll', 'click'];
    evts.forEach((evt) => window.addEventListener(evt, onAct, { passive: true }));

    const timer = setInterval(() => {
      if (typeof document !== 'undefined' && document.hidden) return;
      if (Date.now() - lastActiveAt > 90000) return;
      const actType = activeLesson ? 'video' : (currentTab === 'tutor' ? 'tutor' : 'general');
      sendStudentHeartbeat(activeLesson?.id || selectedLessonId || null, actType, 45)
        .then((st) => { if (st) setStudentScreenTimeStatus(st); })
        .catch(() => {});
    }, 45000);

    return () => {
      clearInterval(timer);
      evts.forEach((evt) => window.removeEventListener(evt, onAct));
    };
  }, [session.user, experienceMode, activeLesson, currentTab, selectedLessonId]);

  const changeTab = (newTab) => {
    if (!VALID_TABS.includes(newTab)) return;
    setCurrentTab(newTab);
    if (typeof window !== 'undefined') window.location.hash = newTab;
  };

  const toggleTheme = () => setTheme((prev) => (prev === 'light' ? 'dark' : 'light'));

  const loadFeed = async () => {
    setLoadingFeed(true);
    setFeedError('');
    try {
      const data = await fetchDailyPlanFeed();
      setDailyPlan(data);
      if (data?.screen_time_status) setStudentScreenTimeStatus(data.screen_time_status);
    } catch (err) {
      setFeedError(err.message || 'Could not fetch daily recommendations');
    } finally {
      setLoadingFeed(false);
    }
  };

  const handleLoginSuccess = (user) => {
    setSessionExpiredNotice('');
    setAuthDeepLink(null);
    setSession({ user, role: user.role, token: localStorage.getItem('edufeedia_token') });
    if (user.role === 'admin' || user.role === 'super_admin') {
      setExperienceMode('admin');
      changeTab('admin');
    } else if (user.role === 'teacher' || user.role === 'school_admin') {
      setExperienceMode('teacher');
      changeTab('teacher');
    } else if (user.role === 'parent') {
      setExperienceMode('parent');
      changeTab('parent');
    } else {
      setExperienceMode('student');
      changeTab('feed');
    }
  };

  const handleLogout = async () => {
    await apiLogout();
    setSession({ user: null, role: 'student', token: '' });
    setActiveChild(null);
  };

  const handleSwitchExperience = (targetMode) => {
    if (experienceMode === 'kids' && targetMode !== 'kids') {
      setPendingTargetMode(targetMode);
      setParentGateOpen(true);
      return;
    }
    setExperienceMode(targetMode);
    if (targetMode === 'parent') changeTab('parent');
    else if (targetMode === 'teacher') changeTab('teacher');
    else if (targetMode === 'admin') changeTab('admin');
    else if (targetMode === 'student') changeTab('feed');
  };

  const handleParentGateSuccess = () => {
    setExperienceMode(pendingTargetMode);
    if (pendingTargetMode === 'parent') changeTab('parent');
    else if (pendingTargetMode === 'teacher') changeTab('teacher');
    else if (pendingTargetMode === 'admin') changeTab('admin');
    else if (pendingTargetMode === 'student') changeTab('feed');
  };

  const handleLaunchKidsMode = async (child) => {
    try {
      await enterKidsMode(child.id);
      setActiveChild(child);
      setExperienceMode('kids');
    } catch (err) {
      alert(err.message || 'Could not start Kids Mode session.');
    }
  };

  const handleSelectLesson = (lesson) => {
    setActiveLesson(lesson);
    if (lesson?.id) setSelectedLessonId(lesson.id);
  };

  const handleCompleteAndQuiz = (lesson) => {
    setActiveLesson(null);
    setQuizLessonTarget(lesson);
    setQuizModalOpen(true);
  };

  const handleOpenTutorFromLesson = (topic, lessonId = null) => {
    const targetId = lessonId || activeLesson?.id || selectedLessonId || null;
    if (targetId) setSelectedLessonId(targetId);
    setActiveLesson(null);
    setTutorFocusTopic(topic || "Newton's Laws");
    changeTab('tutor');
  };

  // Render deep-link activation / password reset screen before login gate
  if (authDeepLink) {
    return (
      <div style={{ minHeight: '100vh', background: 'var(--bg-main)' }}>
        <ActivateInvite
          mode={authDeepLink.mode}
          initialToken={authDeepLink.token}
          onDone={() => {
            setAuthDeepLink(null);
            if (typeof window !== 'undefined') window.history.replaceState({}, '', '/');
          }}
        />
      </div>
    );
  }

  if (!authReady) {
    return (
      <div style={{ minHeight: '100vh', background: 'var(--bg-main)', display: 'flex', alignItems: 'center', justifyContent: 'center', padding: '24px' }}>
        <ViewFallback />
      </div>
    );
  }

  if (!session.user) {
    return (
      <div style={{ minHeight: '100vh', background: 'var(--bg-main)', position: 'relative' }}>
        <div className="bg-ambient-orb orb-1" />
        <div className="bg-ambient-orb orb-2" />
        {sessionExpiredNotice && (
          <div role="alert" style={{
            maxWidth: '480px', margin: '20px auto 0 auto', padding: '14px 20px',
            borderRadius: 'var(--radius-md)', background: 'rgba(239, 68, 68, 0.12)',
            border: '1px solid var(--accent-coral)', color: 'var(--accent-coral)',
            fontSize: '0.9rem', fontWeight: 600, textAlign: 'center', position: 'relative', zIndex: 10,
          }}>
            {sessionExpiredNotice}
          </div>
        )}
        <AuthScreen
          onLoginSuccess={handleLoginSuccess}
          theme={theme}
          toggleTheme={toggleTheme}
          sessionExpiredNotice={sessionExpiredNotice}
        />
      </div>
    );
  }

  return (
    <div style={{ minHeight: '100vh', background: 'var(--bg-main)', position: 'relative' }}>
      <div className="bg-ambient-orb orb-1" />
      <div className="bg-ambient-orb orb-2" />

      <Navbar
        currentTab={currentTab}
        setTab={changeTab}
        user={session.user}
        onLogout={handleLogout}
        theme={theme}
        toggleTheme={toggleTheme}
        experienceMode={experienceMode}
        onSwitchExperience={handleSwitchExperience}
        activeChild={activeChild}
        lang={userLang}
        onOpenParentGate={() => {
          setPendingTargetMode('parent');
          setParentGateOpen(true);
        }}
      />

      <div className="sr-only" aria-live="polite" aria-atomic="true">
        {routeAnnouncement}
      </div>

      <main
        ref={mainContentRef}
        tabIndex={-1}
        style={{ position: 'relative', zIndex: 1, paddingBottom: '60px', outline: 'none' }}
      >
        <Suspense fallback={<ViewFallback />}>
          {currentTab === 'privacy' && (
            <PrivacyCenter user={session.user} lang={userLang} onAccountErased={handleLogout} />
          )}

          {currentTab === 'admin' && (session.user.role === 'school_admin' || session.user.role === 'admin' || session.user.role === 'super_admin') && (
            <AdminConsole user={session.user} lang={userLang} />
          )}

          {currentTab !== 'privacy' && currentTab !== 'admin' && (
            <>
              {experienceMode === 'kids' && activeChild && (
                <KidsDashboard
                  child={activeChild}
                  onOpenParentGate={() => {
                    setPendingTargetMode('parent');
                    setParentGateOpen(true);
                  }}
                  onSwitchChild={(newChild) => handleLaunchKidsMode(newChild)}
                />
              )}

              {experienceMode === 'parent' && (
                <ParentDashboard
                  onLaunchKidsMode={handleLaunchKidsMode}
                  onOpenPrivacy={() => changeTab('privacy')}
                />
              )}

              {experienceMode === 'student' && studentScreenTimeStatus?.is_locked && (
                <BedtimeCurfewScreen
                  childName={session.user.first_name || 'Student'}
                  curfewHours={studentScreenTimeStatus.curfew_start_time ? `${studentScreenTimeStatus.curfew_start_time} - ${studentScreenTimeStatus.curfew_end_time}` : ''}
                  message={studentScreenTimeStatus.lock_message}
                  onOpenParentGate={() => {
                    setPendingTargetMode('parent');
                    setParentGateOpen(true);
                  }}
                />
              )}

              {experienceMode === 'student' && !studentScreenTimeStatus?.is_locked && (
                <>
                  {studentScreenTimeStatus && (
                    <div style={{
                      maxWidth: '1200px', margin: '0 auto 16px auto', padding: '10px 20px',
                      display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: '10px',
                      background: studentScreenTimeStatus.remaining_minutes <= 15 ? 'rgba(239, 68, 68, 0.12)' : 'rgba(255, 255, 255, 0.04)',
                      border: `1px solid ${studentScreenTimeStatus.remaining_minutes <= 15 ? 'rgba(239, 68, 68, 0.3)' : 'var(--border-subtle)'}`,
                      borderRadius: '14px', fontSize: '0.85rem',
                    }}>
                      <span><strong>Daily Learning Screen Time:</strong> {studentScreenTimeStatus.today_minutes}m / {studentScreenTimeStatus.daily_limit_minutes}m ({studentScreenTimeStatus.remaining_minutes}m remaining)</span>
                      {studentScreenTimeStatus.curfew_enabled && (
                        <span style={{ color: 'var(--text-secondary)', fontSize: '0.8rem' }}>
                          Bedtime Curfew: {studentScreenTimeStatus.curfew_start_time} - {studentScreenTimeStatus.curfew_end_time}
                        </span>
                      )}
                    </div>
                  )}

                  {currentTab === 'navigator' && (
                    <LearningNavigator onOpenLesson={handleSelectLesson} onOpenTutor={(topic) => handleOpenTutorFromLesson(topic)} />
                  )}
                  {currentTab === 'feed' && (
                    <DailyPlanFeed
                      dailyPlan={dailyPlan}
                      user={session.user}
                      loading={loadingFeed}
                      error={feedError}
                      onSelectLesson={handleSelectLesson}
                      onOpenQuiz={() => { setQuizLessonTarget(dailyPlan?.items?.[0] || null); setQuizModalOpen(true); }}
                      onOpenTutor={(topic) => handleOpenTutorFromLesson(topic)}
                      onRetry={loadFeed}
                    />
                  )}
                  {currentTab === 'explore' && (
                    <ExploreCatalog onOpenLesson={handleSelectLesson} onOpenQuiz={(lesson) => { setQuizLessonTarget(lesson); setQuizModalOpen(true); }} />
                  )}
                  {currentTab === 'flashcards' && <FlashcardReview lang={userLang} />}
                  {currentTab === 'tutor' && (
                    <SocraticTutorChat activeTopic={tutorFocusTopic} user={session.user} activeLessonId={selectedLessonId || activeLesson?.id} />
                  )}
                  {currentTab === 'challenges' && <ClassChallenges />}
                  {currentTab === 'mastery' && (
                    <MasteryDashboard onStartRevision={(topic) => { setTutorFocusTopic(topic); setSelectedLessonId(null); changeTab('tutor'); }} />
                  )}
                </>
              )}

              {experienceMode === 'teacher' && <TeacherDashboard />}
            </>
          )}
        </Suspense>
      </main>

      {activeLesson && (
        <Suspense fallback={null}>
          <ContentPlayerModal
            lesson={activeLesson}
            onClose={() => setActiveLesson(null)}
            onCompleteAndQuiz={handleCompleteAndQuiz}
            onOpenTutor={handleOpenTutorFromLesson}
          />
        </Suspense>
      )}

      {quizModalOpen && (
        <Suspense fallback={null}>
          <QuizModal
            lesson={quizLessonTarget}
            onClose={() => { setQuizModalOpen(false); setQuizLessonTarget(null); }}
            onQuizComplete={() => loadFeed()}
          />
        </Suspense>
      )}

      <ParentGateModal
        isOpen={parentGateOpen}
        onClose={() => setParentGateOpen(false)}
        onSuccess={handleParentGateSuccess}
      />
    </div>
  );
}
