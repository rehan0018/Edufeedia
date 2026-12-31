// Lightweight dictionary-based i18n helper (English & Hindi) driven by user profile language (D16)
const TRANSLATIONS = {
  en: {
    'nav.navigator': 'Navigator',
    'nav.feed': "Today's Plan",
    'nav.explore': 'Explore',
    'nav.flashcards': 'Flashcards',
    'nav.tutor': 'AI Tutor',
    'nav.challenges': 'Challenges',
    'nav.mastery': 'Mastery',
    'nav.privacy': 'Privacy',
    'nav.admin': 'Admin',
    'nav.teacher': 'Teacher',
    'nav.parent': 'Parent Hub',
    'nav.logout': 'Logout',
    'flashcards.title': 'SM-2 Active Recall Flashcards',
    'flashcards.reveal': 'Reveal Answer',
    'flashcards.empty': 'All caught up! No flashcards due right now.',
    'privacy.title': 'Privacy & Consent Center',
    'admin.title': 'School & Platform Administration',
  },
  hi: {
    'nav.navigator': 'नेविगेटर',
    'nav.feed': 'आज की योजना',
    'nav.explore': 'खोजें',
    'nav.flashcards': 'फ़्लैशकार्ड',
    'nav.tutor': 'AI ट्यूटर',
    'nav.challenges': 'चुनौतियाँ',
    'nav.mastery': 'दक्षता',
    'nav.privacy': 'गोपनीयता',
    'nav.admin': 'प्रशासन',
    'nav.teacher': 'शिक्षक',
    'nav.parent': 'अभिभावक केंद्र',
    'nav.logout': 'लॉग आउट',
    'flashcards.title': 'SM-2 सक्रिय स्मरण फ़्लैशकार्ड',
    'flashcards.reveal': 'उत्तर देखें',
    'flashcards.empty': 'बढ़िया! अभी कोई फ़्लैशकार्ड देय नहीं है।',
    'privacy.title': 'गोपनीयता और सहमति केंद्र',
    'admin.title': 'स्कूल और प्लेटफ़ॉर्म प्रशासन',
  },
};

export function t(key, lang = 'en') {
  const code = (lang || 'en').slice(0, 2).toLowerCase();
  const dict = TRANSLATIONS[code] || TRANSLATIONS.en;
  return dict[key] || TRANSLATIONS.en[key] || key;
}

export function getPreferredLanguage(user) {
  return (
    user?.student_profile?.preferred_language ||
    user?.preferred_language ||
    (typeof localStorage !== 'undefined' && localStorage.getItem('edufeedia_lang')) ||
    'en'
  );
}
