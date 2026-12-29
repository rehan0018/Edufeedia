// ==============================================================================
// Edufeedia Frontend API Client
// Hardened token model:
// - Access JWT kept strictly in memory (never persisted to localStorage)
// - Rotating refresh token stored server-side in an HttpOnly SameSite=Lax cookie
//   (Secure in production/staging) and sent via credentials: 'include'
// - Supports scoped kids token, parent step-up PIN token, and Idempotency-Key
// ==============================================================================

const API_BASE_URL = '/api/v1';

// Clear any legacy tokens left in localStorage from older releases
try {
  localStorage.removeItem('edufeedia_token');
  localStorage.removeItem('edufeedia_refresh_token');
} catch {
  // Ignore storage errors in restricted contexts
}

let authToken = '';
let kidsToken = sessionStorage.getItem('edufeedia_kids_token') || '';
let parentStepUpToken = sessionStorage.getItem('edufeedia_step_up_token') || '';
let currentRole = localStorage.getItem('edufeedia_role') || 'student';
let currentUserData = (() => {
  try {
    return JSON.parse(localStorage.getItem('edufeedia_user') || 'null');
  } catch {
    return null;
  }
})();

let refreshPromise = null;

const makeIdempotencyKey = () => {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID();
  }
  return `idem-${Date.now()}-${Math.random().toString(36).slice(2, 12)}`;
};

export const setAuthSession = (token, user, role = 'student') => {
  authToken = token || '';
  currentUserData = user || null;
  currentRole = role || 'student';
  localStorage.setItem('edufeedia_user', JSON.stringify(currentUserData));
  localStorage.setItem('edufeedia_role', currentRole);
  // Ensure JWTs are never written to localStorage
  localStorage.removeItem('edufeedia_token');
  localStorage.removeItem('edufeedia_refresh_token');
};

export const setKidsToken = (token) => {
  kidsToken = token || '';
  if (kidsToken) sessionStorage.setItem('edufeedia_kids_token', kidsToken);
  else sessionStorage.removeItem('edufeedia_kids_token');
};

export const clearKidsToken = () => setKidsToken('');

export const setParentStepUpToken = (token) => {
  parentStepUpToken = token || '';
  if (parentStepUpToken) sessionStorage.setItem('edufeedia_step_up_token', parentStepUpToken);
  else sessionStorage.removeItem('edufeedia_step_up_token');
};

export const clearAuthSession = () => {
  authToken = '';
  kidsToken = '';
  parentStepUpToken = '';
  currentUserData = null;
  currentRole = 'student';
  localStorage.removeItem('edufeedia_token');
  localStorage.removeItem('edufeedia_refresh_token');
  localStorage.removeItem('edufeedia_user');
  localStorage.removeItem('edufeedia_role');
  sessionStorage.removeItem('edufeedia_kids_token');
  sessionStorage.removeItem('edufeedia_step_up_token');
};

export const getSession = () => ({
  token: authToken,
  user: currentUserData,
  role: currentRole,
});

export const defaultHeaders = (includeStepUp = false) => ({
  'Content-Type': 'application/json',
  ...(authToken ? { Authorization: `Bearer ${authToken}` } : {}),
  ...(includeStepUp && parentStepUpToken ? { 'X-Parent-Verified-Token': parentStepUpToken } : {}),
});

const kidsHeaders = () => ({
  'Content-Type': 'application/json',
  ...(kidsToken ? { Authorization: `Bearer ${kidsToken}` } : (authToken ? { Authorization: `Bearer ${authToken}` } : {})),
});

export async function tryRefreshAccessToken() {
  if (!refreshPromise) {
    refreshPromise = (async () => {
      try {
        const res = await fetch(`${API_BASE_URL}/auth/refresh`, {
          method: 'POST',
          credentials: 'include',
          headers: { 'Content-Type': 'application/json' },
        });
        if (!res.ok) return false;
        const data = await res.json();
        if (data.access_token) {
          setAuthSession(
            data.access_token,
            data.user || currentUserData,
            data.role || currentRole
          );
          return true;
        }
        return false;
      } catch {
        return false;
      } finally {
        refreshPromise = null;
      }
    })();
  }
  return await refreshPromise;
}

export const apiFetch = async (endpoint, options = {}, { useKidsToken = false, includeStepUp = false, _retried = false } = {}) => {
  const url = endpoint.startsWith('http') ? endpoint : `${API_BASE_URL}${endpoint}`;
  const baseHeaders = useKidsToken ? kidsHeaders() : defaultHeaders(includeStepUp);
  const headers = { ...baseHeaders, ...(options.headers || {}) };

  const res = await fetch(url, { ...options, headers, credentials: 'include' });
  if (res.status === 401 && !useKidsToken && !_retried) {
    const refreshed = await tryRefreshAccessToken();
    if (refreshed) {
      return apiFetch(endpoint, options, { useKidsToken, includeStepUp, _retried: true });
    }
  }
  if (res.status === 401) {
    if (!useKidsToken) {
      clearAuthSession();
      if (typeof window !== 'undefined') {
        window.dispatchEvent(new CustomEvent('auth_session_expired', {
          detail: { message: 'Your session has expired. Please sign in again.' },
        }));
      }
    }
    const err = await res.json().catch(() => ({ detail: 'Session expired. Please log in again.' }));
    throw new Error(err.detail || err.message || 'Session expired.');
  }
  if (!res.ok) {
    const errData = await res.json().catch(() => ({ detail: `Request failed with status ${res.status}` }));
    throw new Error(errData.detail || errData.message || `Request failed (${res.status})`);
  }
  return await res.json();
};

// 1. Authentication Services
export const apiLogin = async (email, password) => {
  const res = await fetch(`${API_BASE_URL}/auth/login`, {
    method: 'POST',
    credentials: 'include',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ email, password }),
  });
  if (!res.ok) {
    const errData = await res.json().catch(() => ({ detail: 'Authentication failed' }));
    throw new Error(errData.detail || errData.message || 'Invalid email or password');
  }
  const data = await res.json();
  const userRole = data.role || data.user?.role || 'student';
  const userData = data.user || {
    id: data.user_id,
    email,
    role: userRole,
    first_name: userRole,
    last_name: '',
  };
  setAuthSession(data.access_token, userData, userRole);
  return { ...data, user: userData };
};

export const apiLogout = async () => {
  try {
    if (authToken) {
      await fetch(`${API_BASE_URL}/auth/logout`, {
        method: 'POST',
        credentials: 'include',
        headers: defaultHeaders(),
      });
    }
  } catch {
    // Always clear local session even if server is unreachable
  } finally {
    clearAuthSession();
  }
};

export const apiRegister = async (registerData) => {
  const res = await fetch(`${API_BASE_URL}/auth/register`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(registerData),
  });
  if (!res.ok) {
    const errData = await res.json().catch(() => ({ detail: 'Registration failed' }));
    throw new Error(errData.detail || errData.message || 'Registration failed');
  }
  return await apiLogin(registerData.email, registerData.password);
};

export const apiRegisterParent = async (payload) => {
  const res = await fetch(`${API_BASE_URL}/auth/register-parent`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const errData = await res.json().catch(() => ({ detail: 'Parent registration failed' }));
    throw new Error(errData.detail || errData.message || 'Parent registration failed');
  }
  return await res.json();
};

export const apiActivateInvite = async (token, password, firstName = '', lastName = '') => {
  const res = await fetch(`${API_BASE_URL}/auth/activate-invite`, {
    method: 'POST',
    credentials: 'include',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      token,
      password,
      ...(firstName ? { first_name: firstName } : {}),
      ...(lastName ? { last_name: lastName } : {}),
    }),
  });
  if (!res.ok) {
    const errData = await res.json().catch(() => ({ detail: 'Invitation activation failed' }));
    throw new Error(errData.detail || errData.message || 'Invalid or expired invitation token');
  }
  return await res.json();
};

export const apiForgotPassword = async (email) => {
  const res = await fetch(`${API_BASE_URL}/auth/forgot-password`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ email }),
  });
  if (!res.ok) {
    const errData = await res.json().catch(() => ({ detail: 'Password reset request failed' }));
    throw new Error(errData.detail || 'Password reset request failed');
  }
  return await res.json();
};

export const apiResetPassword = async (token, newPassword) => {
  const res = await fetch(`${API_BASE_URL}/auth/reset-password`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ token, new_password: newPassword }),
  });
  if (!res.ok) {
    const errData = await res.json().catch(() => ({ detail: 'Password reset failed' }));
    throw new Error(errData.detail || 'Password reset failed');
  }
  return await res.json();
};

// 2. Daily Feed & Recommendations
export const fetchDailyPlanFeed = async () => apiFetch('/recommendations/feed');

export const logRecommendationInteraction = async (contentItemId, interactionType, dwellTimeSeconds = 0) =>
  apiFetch('/recommendations/interaction', {
    method: 'POST',
    body: JSON.stringify({
      content_item_id: contentItemId,
      interaction_type: interactionType,
      dwell_time_seconds: Math.max(0, Math.round(dwellTimeSeconds)),
    }),
  });

// 3. Content Progress & Reporting
export const recordLessonProgress = async (contentItemId, progressPercentage = 100, idempotencyKey = makeIdempotencyKey()) =>
  apiFetch('/content/progress', {
    method: 'POST',
    headers: { 'Idempotency-Key': idempotencyKey },
    body: JSON.stringify({ content_item_id: contentItemId, progress_percentage: progressPercentage }),
  });

export const reportContent = async (contentItemId, reason, details = '') =>
  apiFetch('/content/report', {
    method: 'POST',
    body: JSON.stringify({ content_item_id: contentItemId, reason, details }),
  });

// 4. Quizzes
export const fetchQuizForContent = async (contentItemId) => apiFetch(`/quizzes/content/${contentItemId}`);

export const submitQuizAttempt = async (quizId, answers, idempotencyKey = makeIdempotencyKey()) =>
  apiFetch('/quizzes/submit', {
    method: 'POST',
    headers: { 'Idempotency-Key': idempotencyKey },
    body: JSON.stringify({
      quiz_id: quizId,
      answers: answers.map((a) => ({ question_id: a.question_id, selected_answer: a.selected_answer })),
    }),
  });

export const apiGenerateQuizDraft = async (subject, topic, gradeLevel = 10, numQuestions = 3) =>
  apiFetch('/quizzes/generate-draft', {
    method: 'POST',
    body: JSON.stringify({ subject, topic, grade_level: gradeLevel, num_questions: numQuestions }),
  });

export const apiCreateCustomQuiz = async (quizData) =>
  apiFetch('/quizzes/custom', {
    method: 'POST',
    body: JSON.stringify(quizData),
  });

// 5. Flashcards & SM-2 Active Recall (D2)
export const fetchFlashcardDeck = async () => apiFetch('/flashcards/deck');

export const reviewFlashcard = async (flashcardId, quality) =>
  apiFetch('/flashcards/review', {
    method: 'POST',
    body: JSON.stringify({ flashcard_id: flashcardId, quality }),
  });

// 6. Socratic AI Tutor
export const askSocraticTutor = async (question, options = {}) => {
  const payload = { question };
  if (typeof options === 'string') {
    payload.content_item_id = options;
  } else if (options && typeof options === 'object') {
    if (options.contentItemId) payload.content_item_id = options.contentItemId;
    if (options.conversationHistory?.length) payload.conversation_history = options.conversationHistory;
    if (options.provider && options.provider !== 'auto') payload.provider = options.provider;
    if (options.resourceType && options.resourceType !== 'all') payload.resource_type = options.resourceType;
    if (options.conversationId) payload.conversation_id = options.conversationId;
  }
  return apiFetch('/tutor/ask', { method: 'POST', body: JSON.stringify(payload) });
};

export const reportTutorResponse = async ({
  conversationId = null,
  question = null,
  responseText = '',
  reason = 'Inaccurate or out of syllabus',
  topic = null,
  contentItemId = null,
  details = '',
} = {}) =>
  apiFetch('/tutor/report', {
    method: 'POST',
    body: JSON.stringify({
      conversation_id: conversationId,
      question,
      response_text: responseText,
      reason,
      topic,
      content_item_id: contentItemId,
      details,
    }),
  });

// 7. Student Analytics, Screen Time & Challenges
export const fetchMasteryAnalytics = async () => apiFetch('/students/analytics/mastery');
export const fetchLearningHealth = async () => apiFetch('/students/analytics/learning-health');
export const fetchWeeklyChallenge = async () => apiFetch('/challenges/weekly');
export const fetchClassLeaderboard = async () => apiFetch('/challenges/class-leaderboard');
export const fetchMyPersonalGrowth = async () => apiFetch('/challenges/my-growth');
export const fetchStudentScreenTimeStatus = async () => apiFetch('/students/screen-time-status');

export const sendStudentHeartbeat = async (contentItemId = null, activityType = 'general', activeSeconds = 30) =>
  apiFetch('/students/heartbeat', {
    method: 'POST',
    body: JSON.stringify({ content_item_id: contentItemId, activity_type: activityType, active_seconds: activeSeconds }),
  });

// 8. Explore Catalog
export const fetchExploreCatalog = async (params = {}, fetchOptions = {}) => {
  const queryParams = new URLSearchParams();
  if (params.query) queryParams.append('query', params.query);
  if (params.subject && params.subject !== 'All') queryParams.append('subject', params.subject);
  if (params.grade_level) queryParams.append('grade_level', params.grade_level);
  if (params.content_type) queryParams.append('content_type', params.content_type);
  const suffix = queryParams.toString() ? `?${queryParams.toString()}` : '';
  return apiFetch(`/content/explore${suffix}`, fetchOptions);
};

// 9. Teacher, Ingestion & Moderation (D5, D10)
export const fetchTeacherPendingQueue = async () => apiFetch('/content/ingestion/pending');
export const submitIngestionUrl = async (payload) =>
  apiFetch('/content/ingestion/submit', { method: 'POST', body: JSON.stringify(payload) });
export const reviewStagedContent = async (contentId, action, notes = '') =>
  apiFetch(`/content/ingestion/${contentId}/review`, {
    method: 'POST',
    body: JSON.stringify({ action, moderator_notes: notes }),
  });

export const fetchTeacherClasses = async () => apiFetch('/teachers/classes');
export const fetchClassAnalytics = async (classId) => apiFetch(`/teachers/classes/${classId}/analytics`);
export const fetchTeacherInterventions = async () => apiFetch('/teachers/interventions');
export const createTeacherAssignment = async (payload) =>
  apiFetch('/teachers/assignments', { method: 'POST', body: JSON.stringify(payload) });
export const fetchModerationQueue = async () => apiFetch('/teachers/moderation-queue');
export const moderateContentReport = async (reportId, status, actionTaken = '') =>
  apiFetch('/teachers/moderate-report', {
    method: 'POST',
    body: JSON.stringify({ report_id: reportId, status, action_taken: actionTaken }),
  });
export const fetchModerationStats = async () => apiFetch('/moderation/stats');

// 10. Parent Portal & Supervision
export const fetchParentStudentSummary = async () => {
  const students = await apiFetch('/parents/students');
  if (!students || students.length === 0) return null;
  const firstStudent = students[0];
  try {
    const summary = await apiFetch(`/parents/student/${firstStudent.student_id}/progress`);
    return { student: firstStudent, summary };
  } catch {
    return { student: firstStudent, summary: null };
  }
};

export const fetchStudentScreenTime = async (studentId) => apiFetch(`/parents/student/${studentId}/screen-time`);
export const fetchParentWeeklySummary = async (studentId) => apiFetch(`/parents/student/${studentId}/weekly-summary`);
export const fetchStudentSafetyIncidents = async (studentId) => apiFetch(`/parents/student/${studentId}/safety-incidents`);
export const fetchChildSafetyIncidents = async (childId) => apiFetch(`/parents/children/${childId}/safety-incidents`);
export const fetchStudentTransparencyLog = async (studentId, limit = 50) =>
  apiFetch(`/parents/student/${studentId}/transparency-log?limit=${limit}`);

export const updateStudentScreenTimePolicy = async (studentId, policyData) =>
  apiFetch(`/parents/student/${studentId}/screen-time/policy`, {
    method: 'POST',
    body: JSON.stringify(policyData),
  }, { includeStepUp: true });

export const fetchParentChildren = async () => apiFetch('/parents/children');
export const createChildProfile = async (childData) =>
  apiFetch('/parents/children', { method: 'POST', body: JSON.stringify(childData) });
export const updateChildProfile = async (childId, childData) =>
  apiFetch(`/parents/children/${childId}`, { method: 'PUT', body: JSON.stringify(childData) });
export const deleteChildProfile = async (childId) =>
  apiFetch(`/parents/children/${childId}`, { method: 'DELETE' }, { includeStepUp: true });
export const updateChildControls = async (childId, controlsData) =>
  apiFetch(`/parents/children/${childId}/controls`, { method: 'PUT', body: JSON.stringify(controlsData) }, { includeStepUp: true });
export const setChildContentApproval = async (childId, contentItemId, status, notes = '') =>
  apiFetch(`/parents/children/${childId}/approve-content`, {
    method: 'POST',
    body: JSON.stringify({ content_item_id: contentItemId, status, notes }),
  }, { includeStepUp: true });
export const updateChildScreenTime = async (childId, screenTimeData) =>
  apiFetch(`/parents/children/${childId}/screen-time`, { method: 'PUT', body: JSON.stringify(screenTimeData) }, { includeStepUp: true });
export const extendChildScreenTime = async (childId, extraMinutes = 15, idempotencyKey = makeIdempotencyKey()) =>
  apiFetch(`/parents/children/${childId}/screen-time/extend`, {
    method: 'POST',
    headers: { 'Idempotency-Key': idempotencyKey },
    body: JSON.stringify({ extra_minutes: extraMinutes }),
  }, { includeStepUp: true });
export const fetchChildDashboard = async (childId) => apiFetch(`/parents/children/${childId}/dashboard`);

export const enterKidsMode = async (childId) => {
  const data = await apiFetch(`/parents/children/${childId}/enter-kids-mode`, { method: 'POST' });
  if (data?.access_token) setKidsToken(data.access_token);
  return data;
};

export const verifyParentPin = async (pin) => {
  const data = await apiFetch('/parents/verify-pin', {
    method: 'POST',
    body: JSON.stringify({ pin }),
  });
  if (data?.verified && data?.step_up_token) {
    setParentStepUpToken(data.step_up_token);
  }
  return data;
};

export const setParentPin = async (pin, oldPin = null) =>
  apiFetch('/parents/pin', {
    method: 'POST',
    body: JSON.stringify({ pin, ...(oldPin ? { old_pin: oldPin } : {}) }),
  }, { includeStepUp: true });

export const pairDeviceToken = async ({ childId = null, studentUserId = null }) =>
  apiFetch('/device-protection/pair', {
    method: 'POST',
    body: JSON.stringify({
      ...(childId ? { child_id: childId } : {}),
      ...(studentUserId ? { student_user_id: studentUserId } : {}),
    }),
  });

// 11. Scoped Kids Mode Endpoints (C1/C2)
export const fetchKidsAdventure = async (childId) => apiFetch(`/kids/${childId}/adventure`, {}, { useKidsToken: true });
export const fetchKidsFeed = async (childId, limit = 6) => apiFetch(`/kids/${childId}/feed?limit=${limit}`, {}, { useKidsToken: true });
export const fetchKidsExplain = async (childId, contentId) => apiFetch(`/kids/${childId}/feed/explain/${contentId}`, {}, { useKidsToken: true });
export const recordKidsActivity = async (childId, activityData) =>
  apiFetch(`/kids/${childId}/activity`, { method: 'POST', body: JSON.stringify(activityData) }, { useKidsToken: true });
export const submitKidsQuiz = async (childId, quizId, selectedOption) =>
  apiFetch(`/kids/${childId}/quiz/submit`, { method: 'POST', body: JSON.stringify({ quiz_id: quizId, selected_option: selectedOption }) }, { useKidsToken: true });
export const fetchKidsAchievements = async (childId) => apiFetch(`/kids/${childId}/achievements`, {}, { useKidsToken: true });
export const fetchKidsScreenTimeStatus = async (childId) => apiFetch(`/kids/${childId}/screen-time-status`, {}, { useKidsToken: true });
export const searchKidsContent = async (childId, query) =>
  apiFetch(`/kids/${childId}/safe-search?q=${encodeURIComponent(query)}`, {}, { useKidsToken: true });

// 12. Discovery Engine
export const discoverySearch = async ({ query, grade, board, depth, formatPref } = {}) => {
  const params = new URLSearchParams();
  if (query) params.append('q', query);
  if (grade) params.append('grade', grade);
  if (board) params.append('board', board);
  if (depth) params.append('depth', depth);
  if (formatPref) params.append('format_pref', formatPref);
  const endpoint = (authToken && currentRole === 'student') ? '/students/discovery/search' : '/discovery/search';
  return apiFetch(`${endpoint}?${params.toString()}`);
};
export const submitDiscoveryQuiz = async (quizSubmission) =>
  apiFetch('/students/discovery/quiz-submit', { method: 'POST', body: JSON.stringify(quizSubmission) });
export const recordDiscoveryEngagement = async (engagementData) =>
  apiFetch('/students/discovery/resource-engagement', { method: 'POST', body: JSON.stringify(engagementData) });
export const fetchDiscoverySources = async () => apiFetch('/discovery/sources');
export const fetchDiscoveryPolicy = async () => apiFetch('/discovery/scoring-policy');
export const fetchMasteryHistory = async (limit = 20) => apiFetch(`/students/discovery/mastery-history?limit=${limit}`);

// 13. Privacy & Consent Center (D3)
export const fetchConsentStatus = async (studentId = null) =>
  apiFetch(`/privacy/consent-status${studentId ? `?student_id=${encodeURIComponent(studentId)}` : ''}`);
export const requestParentVerification = async (parentEmail, studentId = null) =>
  apiFetch('/privacy/request-parent-verification', {
    method: 'POST',
    body: JSON.stringify({ parent_email: parentEmail, ...(studentId ? { student_id: studentId } : {}) }),
  });
export const verifyParentOtp = async (parentEmail, otpCode, studentId = null, consentScope = null) =>
  apiFetch('/privacy/verify-parent-otp', {
    method: 'POST',
    body: JSON.stringify({
      parent_email: parentEmail,
      otp_code: otpCode,
      ...(studentId ? { student_id: studentId } : {}),
      ...(consentScope ? { consent_scope: consentScope } : {}),
    }),
  });
export const revokeParentalConsent = async (parentEmail, studentId = null, reason = 'Guardian requested consent withdrawal') =>
  apiFetch('/privacy/revoke-consent', {
    method: 'POST',
    body: JSON.stringify({ parent_email: parentEmail, ...(studentId ? { student_id: studentId } : {}), reason }),
  });
export const exportMyData = async () => apiFetch('/privacy/export-my-data');
export const deleteMyData = async (studentId = null) =>
  apiFetch(`/privacy/delete-my-data${studentId ? `?student_id=${encodeURIComponent(studentId)}` : ''}`, { method: 'DELETE' });

// 14. Admin Console (D4)
export const fetchAdminRecords = async () => apiFetch('/admin/records');
export const fetchAdminInvitations = async () => apiFetch('/admin/invitations');
export const inviteTeacher = async (payload) =>
  apiFetch('/admin/invite-teacher', { method: 'POST', body: JSON.stringify(payload) });
export const revokeInvitation = async (invitationId) =>
  apiFetch(`/admin/invitations/${invitationId}`, { method: 'DELETE' });
export const fetchAdminSchools = async () => apiFetch('/admin/schools');
export const createSchool = async (payload) =>
  apiFetch('/admin/schools', { method: 'POST', body: JSON.stringify(payload) });
export const fetchAdminClasses = async () => apiFetch('/admin/classes');
export const createSchoolClass = async (payload) =>
  apiFetch('/admin/classes', { method: 'POST', body: JSON.stringify(payload) });
export const fetchAdminExportJson = async (type = 'students') => apiFetch(`/admin/exports/${type}`);
export const downloadAdminExcel = async () => {
  const res = await fetch(`${API_BASE_URL}/admin/export-excel`, { headers: defaultHeaders() });
  if (!res.ok) throw new Error('Excel export failed');
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = 'edufeedia_database_records.xlsx';
  a.click();
  URL.revokeObjectURL(url);
};
