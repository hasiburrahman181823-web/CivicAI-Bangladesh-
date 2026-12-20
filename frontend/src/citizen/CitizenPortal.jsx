import {draftRequest} from './draftStorage';
import React, {lazy, Suspense, useEffect, useId, useRef, useState} from 'react';
import {
  ArrowLeft, ArrowRight, Bot, CheckCircle2, ClipboardList, Construction,
  Download, Droplets, FileText, Info, MapPin, Moon, Paperclip, Search, ShieldCheck,
  Sparkles, Sun, Trash2, UserRound, X, Zap,
} from 'lucide-react';
import {request} from '../api/client';
import {complaintCategoryFeedback, evidenceFeedback, photoAccept, validPhoto} from '../api/evidence';
import {TicketActivity} from '../components/TicketActivity';
import {AdminPasswordRecovery, FirstAdminSetup, PasswordRecovery, RecoveryCode, recoveryLabel} from './AccountRecovery';
import {PublicDashboard} from './PublicDashboard';
import {CivicAssistant} from '../components/CivicIntelligence';
import {copy} from './copy';
import {ComplaintLocation} from './ComplaintLocation';
import {detectComplaintLanguage} from './detectComplaintLanguage';
import {translateWorkspace, WorkspaceLanguage} from '../workspaceLanguage';
import './portal.css';

const Workspace = lazy(() => import('../Workspace'));
const launchYear = 2026;
const issueIcons = [Construction, Droplets, Trash2, Zap];
const issueCategories = ['Road', 'Water', 'Waste', 'Electricity'];
const languages = ['Bangla', 'English', 'Banglish'];
const complaintMinimumLength = 5;
const emptyForm = {area: '', text: '', category: '', time: '', language: '', location: null, mobile: ''};
const isPreview = import.meta.env.VITE_UI_PREVIEW === '1';
const hasLocalEmailPreview = Boolean(document.querySelector('meta[name="civicai-preview-inbox"]'));
const mobileFormat = /^(?:\+?88)?01[3-9][0-9]{8}$/;

function errorCopy(t, problem, context) {
  const mismatch = complaintCategoryFeedback(problem, t === copy.bn ? 'bn' : 'en');
  if (mismatch) return mismatch;
  if (problem.message?.startsWith('Description location does not match')) return t === copy.bn
    ? 'বর্ণনায় বলা জায়গা ও ম্যাপের নির্বাচিত জায়গা মিলছে না। বর্ণনা ঠিক করুন অথবা ম্যাপে সঠিক জায়গা বেছে নিন।'
    : 'The place in your description does not match the map pin. Correct the description or select the matching place on the map.';
  if (problem.message?.startsWith('The named location in the description could not be verified')) return t === copy.bn
    ? 'বর্ণনার জায়গার নাম যাচাই করা যাচ্ছে না। ম্যাপে দেখানো জায়গার নাম ব্যবহার করে সঠিক pin বেছে নিন।'
    : 'We could not verify the place name in the description. Use the place name shown on the map and select its pin.';
  if (problem.message === 'Describe an issue in a supported complaint category') return t.outsideCategory;
  if (problem.message === 'Remove directed abuse and describe the incident') return t === copy.bn
    ? 'ঘটনার বিবরণ রাখুন এবং ব্যক্তিগত গালিগালাজ সরান।' : 'Remove directed abuse and describe the incident.';
  if (problem.message === 'Remove advertising or repeated spam before submitting') return t === copy.bn
    ? 'বিজ্ঞাপন বা একই কথার পুনরাবৃত্তি সরিয়ে সমস্যাটি লিখুন।' : 'Remove advertising or repeated spam and describe the issue.';
  if (problem.message?.startsWith('Only mapped locations within Dhaka district are accepted')) return t === copy.bn
    ? 'শুধু ঢাকা জেলার অভিযোগ গ্রহণ করা হয়। মানচিত্রে ঢাকা জেলার স্থান নির্বাচন করুন।'
    : 'Only complaints within Dhaka district are accepted. Select a Dhaka map pin.';
  if (problem.status === 429) return t.rateLimited;
  if (!problem.status || problem.status >= 500 || problem.status < 400) return t.serviceUnavailable;
  if (context === 'track') return t.trackMissing;
  if (context === 'auth') {
    if (problem.status === 422) return t.auth.invalidFields;
    return t.auth.failed;
  }
  if (context === 'report') {
    if (problem.status === 403) return t.reportConnection;
    if (Array.isArray(problem.fields) &&
        problem.fields.some(item => item?.field?.split('.').at(-1) === 'occurred_at')) return t.invalidTime;
  }
  return t.invalidReport;
}

function Brand({t}) {
  return <a className="citizen-brand" href="#home">
    <img src="/favicon.svg" alt="" width="40" height="40"/>
    <span><strong>{t.brand}</strong><small>{t.country}</small></span>
  </a>;
}

function LanguageSwitcher({language, onChange, label}) {
  return <div className="citizen-language" role="group" aria-label={label}>
    <button type="button" lang="bn" aria-pressed={language === 'bn'} onClick={() => onChange('bn')}>বাংলা</button>
    <button type="button" lang="en" aria-pressed={language === 'en'} onClick={() => onChange('en')}>EN</button>
  </div>;
}

function HeroOverview({t, language, headingRef, show}) {
  const [summary, setSummary] = useState(null);
  const labels = t.homeReport;
  const number = new Intl.NumberFormat(language === 'bn' ? 'bn-BD' : 'en-GB');

  useEffect(() => {
    if (!show || isPreview) return;
    const abort = new AbortController();
    request('/public/summary', {signal: abort.signal})
      .then(result => { if (!abort.signal.aborted) setSummary(result); })
      .catch(() => {});
    return () => abort.abort();
  }, [show]);

  return <div className="citizen-hero-copy">
    <div className="citizen-service"><span>{t.service}</span><i aria-hidden="true"/><span>{labels.serviceDetail}</span></div>
    <h1 tabIndex={-1} ref={headingRef}>{t.heading[0]} <em>{t.heading[1]}</em></h1>
    <p>{t.intro}</p>
    <div className="citizen-hero-links">
      <div className="citizen-hero-banner">
        <div className="citizen-hero-banner-copy">
          <strong>{labels.bannerTitle}</strong>
          <span>{labels.bannerSubtitle}</span>
        </div>
      </div>
      <a className="citizen-button citizen-hero-track" href="#track">
        {t.trackLink}<ArrowRight size={18} aria-hidden="true"/>
      </a>
    </div>
    {summary && <dl className="citizen-hero-numbers">
      {[[labels.totals, summary.total], [labels.resolved, summary.resolved], [labels.active, summary.in_progress]].map(([label, value]) => (
        <div key={label}><dt>{label}</dt><dd>{number.format(value)}</dd></div>
      ))}
    </dl>}
  </div>;
}

export function CitizenPortal() {
  const [language, setLanguage] = useState(() => localStorage.getItem('civic-language') === 'en' ? 'en' : 'bn');
  const [dark, setDark] = useState(() => localStorage.getItem('civic-theme') === 'dark');
  const [route, setRoute] = useState(() => window.location.hash);
  const [session, setSession] = useState(null);
  const [account, setAccount] = useState(false);
  const [checkingSession, setCheckingSession] = useState(!isPreview);
  const [models, setModels] = useState(null);
  const [recovery, setRecovery] = useState(null);
  const [accountError, setAccountError] = useState(null);
  const [trackingReceipt, setTrackingReceipt] = useState(null);
  const trackHeading = useRef(null);
  const reportPanel = useRef(null);
  const homeHeading = useRef(null);
  const dashboardHeading = useRef(null);
  const t = copy[language];
  const dashboard = route === '#dashboard';
  const emailTicket = route.startsWith('#track?') ? new URLSearchParams(route.slice(7)).get('ticket') : null;
  const tracking = route === '#track' || Boolean(emailTicket);
  const profile = !isPreview && route === '#profile';
  const admin = !isPreview && route === '#admin';
  const recovering = !isPreview && (route === '#forgot-password' || route === '#reset-password' || route.startsWith('#reset-password/'));
  const settingUpAdmin = !isPreview && route === '#admin-setup';
  const resettingAdmin = !isPreview && route === '#admin-reset';
  const showingRecovery = recovering || settingUpAdmin || resettingAdmin;
  const workspaceOpen = (admin && session?.role === 'admin') || (isPreview && route === '#admin-preview');
  const languageControl = <LanguageSwitcher language={language} onChange={setLanguage} label={t.language}/>;
  const workspaceLanguage = {language, t: (message, values) => translateWorkspace(language, message, values)};

  useEffect(() => {
    let active = true;
    if (!isPreview) {
      request('/health').then(value => { if (active) setModels(value); }).catch(() => {});
      request('/auth/recovery/options')
        .then(value => { if (active) setRecovery(value); })
        .catch(() => { if (active) setRecovery({email_recovery: false, admin_setup: false, admin_reset: false}); });
      request('/auth/me')
        .then(value => { if (active) setSession(value); })
        .catch(error => { if (active && error.status !== 401) setAccountError(error); })
        .finally(() => { if (active) setCheckingSession(false); });
    }
    function hashChanged() { setRoute(window.location.hash); }
    window.addEventListener('hashchange', hashChanged);
    return () => {
      active = false;
      window.removeEventListener('hashchange', hashChanged);
    };
  }, []);

  useEffect(() => {
    document.documentElement.lang = language;
    localStorage.setItem('civic-language', language);
  }, [language]);

  useEffect(() => {
    const theme = dark ? 'dark' : 'light';
    document.documentElement.dataset.theme = theme;
    localStorage.setItem('civic-theme', theme);
  }, [dark]);

  useEffect(() => {
    const section = dashboard ? dashboardHeading.current
      : tracking ? trackHeading.current
      : route === '#report' ? reportPanel.current
      : route === '#home' ? homeHeading.current : null;
    if (section && !workspaceOpen) {
      if (route === '#home') {
        section.focus({preventScroll: true});
        window.scrollTo(0, 0);
      } else {
        section.focus();
      }
    }
  }, [dashboard, route, workspaceOpen]);

  async function signOut() {
    try {
      await request('/auth/logout', {method: 'POST'});
      setSession(null);
      setAccountError(null);
    } catch (error) {
      setAccountError(error);
    }
  }

  function signedIn(value) {
    setSession(value);
    setAccount(false);
    setAccountError(null);
    if (!admin && !emailTicket) window.location.hash = account === 'report' ? 'report' : 'dashboard';
  }

  function trackReport(receipt) {
    setTrackingReceipt(receipt);
    window.location.hash = 'track';
  }

  return <>
    <div className="citizen-shell" hidden={workspaceOpen}>
      <a className="citizen-skip" href="#content">{t.skip}</a>
      <header className="citizen-header">
        <div className="citizen-container citizen-header-inner">
          <Brand t={t}/>
          <nav className="citizen-nav" aria-label={t.navigation}>
            <a href="#home" aria-current={!route || route === '#home' ? 'page' : undefined}>{t.home}</a>
            <a href="#dashboard" aria-current={dashboard ? 'page' : undefined}>{t.dashboard.nav}</a>
            <a href="#report" aria-current={route === '#report' ? 'page' : undefined}>{t.report}</a>
            <a href="#track" aria-current={tracking ? 'page' : undefined}>{t.track}</a>
          </nav>
          <div className="citizen-actions">
            {languageControl}
            <button type="button" className="citizen-account citizen-theme" aria-label={dark ? t.dayMode : t.nightMode}
              onClick={() => setDark(value => !value)}>
              {dark ? <Sun size={17} aria-hidden="true"/> : <Moon size={17} aria-hidden="true"/>}
            </button>
            {session
              ? <a className="citizen-account" href="#profile" aria-current={profile ? 'page' : undefined}>
                <UserRound size={17} aria-hidden="true"/>{t.profile.title}
              </a>
              : <button type="button" className="citizen-account" disabled={isPreview || checkingSession} onClick={() => setAccount(true)}>
                <UserRound size={17} aria-hidden="true"/>{t.signIn}
              </button>}
          </div>
        </div>
      </header>

      {isPreview && <div className="citizen-preview">
        <span>{t.preview}</span><a href="#admin-preview">{workspaceLanguage.t('Preview admin workspace')}</a>
      </div>}
      {accountError && <p className="citizen-container citizen-error" role="alert">{errorCopy(t, accountError, 'auth')}</p>}

      <main className="citizen-main" id="content" tabIndex={-1}>
        <div hidden={dashboard || tracking || profile || admin || showingRecovery}>
          <section className="citizen-hero">
            <div className="citizen-hero-photo" aria-hidden="true">
              <svg viewBox="0 0 1536 1024" preserveAspectRatio="xMaxYMin slice" role="presentation">
                <image href="/civicai-help-desk.webp" width="1536" height="1024"/>
                <rect x="1138" y="315" width="193" height="31" rx="15" fill="#007f61"/>
                <text x="1152" y="336" fill="#f7c646" fontSize="17">✳</text>
                <text x="1172" y="335" fill="white" fontSize="15" fontWeight="700" fontFamily="Noto Sans Bengali, sans-serif">২৪ ঘণ্টা অনলাইন সেবা</text>
                <rect x="1144" y="390" width="204" height="28" fill="#f4f7ef"/>
                <text x="1156" y="409" fill="#145842" fontSize="16" fontWeight="700" fontFamily="Noto Sans Bengali, sans-serif">ঢাকার জনগণের জন্য</text>
              </svg>
            </div>
            <div className="citizen-hero-waves" aria-hidden="true"/>
            <div className="citizen-container citizen-hero-inner">
              <HeroOverview t={t} language={language} headingRef={homeHeading} show={!dashboard && !tracking && !profile && !admin && !showingRecovery}/>
              <section className="citizen-card citizen-report" id="report" tabIndex={-1} ref={reportPanel} aria-label={t.formTitle}>
                <ComplaintForm t={t} language={language} onTrack={trackReport}
                  session={session} checkingSession={checkingSession} onExpired={() => setSession(null)}
                  onSignIn={() => setAccount('report')}/>
              </section>
            </div>
          </section>
          <section className="citizen-container citizen-issues">
            <h2>{t.issuesTitle}</h2>
            <ul>
              {t.issues.map(([title, detail], index) => {
                const Icon = issueIcons[index];
                return <li key={title}><span className="citizen-issue-icon"><Icon size={22} aria-hidden="true"/></span><div><h3>{title}</h3><p>{detail}</p></div></li>;
              })}
            </ul>
          </section>
        </div>
        {dashboard && <WorkspaceLanguage.Provider value={workspaceLanguage}>
          <PublicDashboard t={t} language={language} headingRef={dashboardHeading} models={models}
            preview={isPreview} session={session} onSignIn={() => setAccount(true)}/>
        </WorkspaceLanguage.Provider>}
        {tracking && <section className="citizen-container citizen-tracking">
          <a className="citizen-back" href="#home"><ArrowLeft size={17} aria-hidden="true"/>{t.home}</a>
          <div className="citizen-card">
            <CardHeader Icon={Search} title={t.track} intro={t.trackIntro} headingRef={trackHeading} primaryHeading/>
            {emailTicket
              ? <OwnedTracking t={t} language={language} ticketId={emailTicket} session={session} checkingSession={checkingSession}
                  onSignIn={() => setAccount(true)}/>
              : <TrackingForm t={t} receipt={trackingReceipt}/>}
          </div>
        </section>}
        {showingRecovery && <section className="citizen-container citizen-tracking">
          <a className="citizen-back" href={recovering ? '#home' : '#admin'}>
            <ArrowLeft size={17} aria-hidden="true"/>{recovering ? t.home : t.workspace}
          </a>
          <div className="citizen-card citizen-profile">
            {settingUpAdmin
              ? <FirstAdminSetup t={t} language={language} enabled={recovery ? recovery.admin_setup : null} onComplete={() => {
                setSession(null);
                setRecovery(current => current && {...current, admin_setup: false});
              }}/>
              : resettingAdmin
                ? <AdminPasswordRecovery t={t} language={language} enabled={recovery ? recovery.admin_reset : null}
                  onComplete={() => {
                    setSession(null);
                    setRecovery(current => current && {...current, admin_reset: false});
                  }}/>
                : <PasswordRecovery key={route} t={t} language={language} route={route} emailAvailable={recovery?.email_recovery}
                  onReset={() => setSession(null)} onSignIn={() => setAccount(true)}/>}
          </div>
        </section>}
        {(profile || admin) && <section className="citizen-container citizen-tracking">
          <a className="citizen-back" href="#home"><ArrowLeft size={17} aria-hidden="true"/>{t.home}</a>
          <div className="citizen-card citizen-profile">
            <CardHeader Icon={admin ? ShieldCheck : UserRound} title={admin ? t.workspace : t.profile.title}
              intro={admin ? t.auth.adminHelp : t.profile.intro} primaryHeading/>
            {checkingSession
              ? <p role="status">{t.auth.wait}</p>
              : admin
                ? session
                  ? <div className="citizen-profile-actions">
                    <p>{t.auth.adminOnly}</p>
                    <button className="citizen-text-button" type="button" onClick={signOut}>{t.signOut}</button>
                  </div>
                  : <AccountForm t={t} admin onLogin={signedIn}/>
                : session
                  ? <CitizenProfile key={session.email} t={t} language={language} session={session}
                    onSignOut={signOut} onExpired={() => { setSession(null); setAccount(true); }}/>
                  : <div className="citizen-form">
                    <button className="citizen-button citizen-submit" type="button" onClick={() => setAccount(true)}>{t.signIn}</button>
                    <a className="citizen-text-button" href="#forgot-password">{recoveryLabel(language, 'forgot')}</a>
                  </div>}
            {admin && recovery?.admin_setup && <a className="citizen-text-button citizen-admin-link" href="#admin-setup">
              {recoveryLabel(language, 'admin')}
            </a>}
            {admin && recovery?.admin_reset && <a className="citizen-text-button citizen-admin-link" href="#admin-reset">
              {recoveryLabel(language, 'adminReset')}
            </a>}
          </div>
        </section>}
      </main>

      {!admin && !isPreview && !showingRecovery && <CivicAssistant language={language} t={t} TrackingForm={TrackingForm}/>}
      <footer className="citizen-footer">
        <div className="citizen-container citizen-footer-inner">
          <Brand t={t}/>
          <p>{t.footer}</p>
          <small className="citizen-copyright">© <time dateTime={String(launchYear)}>{launchYear}</time> CivicAI</small>
        </div>
      </footer>
      {account && <AccountDialog t={t} language={language} onClose={() => setAccount(false)} onLogin={signedIn}/>}
    </div>
    {workspaceOpen && <WorkspaceLanguage.Provider value={workspaceLanguage}>
      <Suspense fallback={<p className="citizen-loading" role="status">{t.auth.wait}</p>}>
        <Workspace initialSession={session} languageControl={languageControl} preview={isPreview} dark={dark} setDark={setDark}
          onExit={() => { window.location.hash = 'dashboard'; }} onLogout={() => setSession(null)}/>
      </Suspense>
    </WorkspaceLanguage.Provider>}
  </>;
}

function CardHeader({Icon, title, intro, headingRef, primaryHeading = false}) {
  return <div className="citizen-card-header">
    <span className="citizen-card-icon"><Icon size={23} aria-hidden="true"/></span>
    <div>
      <div className="citizen-card-title">
        {primaryHeading
          ? <h1 ref={headingRef} tabIndex={-1}>{title}</h1>
          : <h2 ref={headingRef} tabIndex={headingRef ? -1 : undefined}>{title}</h2>}
      </div>
      <p>{intro}</p>
    </div>
  </div>;
}

function ComplaintForm({t, language, onTrack, session, checkingSession, onExpired, onSignIn}) {
  const [form, setForm] = useState(emptyForm);
  const [receipt, setReceipt] = useState(null);
  const [action, setAction] = useState(null);
  const [error, setError] = useState(null);
  const [suggestion, setSuggestion] = useState(null);
  const [evidence, setEvidence] = useState(null);
  const [draftStatus, setDraftStatus] = useState('');
  const draftKey = session?.email ?? 'guest';
  const draftWords = language === 'bn' ? {
    save: 'খসড়া রাখুন', load: 'খসড়া খুলুন', remove: 'খসড়া মুছুন',
    help: 'এই ব্রাউজারে লেখা ও সংযুক্তি থাকবে। মোবাইল নম্বর রাখা হবে না।',
    saved: 'খসড়া রাখা হয়েছে।', loaded: 'খসড়া খোলা হয়েছে।', removed: 'খসড়া মুছে ফেলা হয়েছে।',
    missing: 'কোনো খসড়া নেই।', failed: 'ব্রাউজারে খসড়াটি ব্যবহার করা যাচ্ছে না।',
  } : {
    save: 'Save draft', load: 'Restore draft', remove: 'Delete draft',
    help: 'This browser stores the text and attachment. Your phone number is excluded.',
    saved: 'Draft saved.', loaded: 'Draft restored.', removed: 'Draft deleted.',
    missing: 'No draft found.', failed: 'Draft storage is unavailable in this browser.',
  };

  async function manageDraft(operation) {
    setAction('draft');
    setDraftStatus('');
    try {
      if (operation === 'put') {
        const {mobile, ...draftForm} = form;
        await draftRequest('put', draftKey, {form: draftForm, evidence});
        setDraftStatus('saved');
      } else if (operation === 'delete') {
        await draftRequest('delete', draftKey);
        setDraftStatus('removed');
      } else {
        const draft = await draftRequest('get', draftKey);
        if (draft) {
          const {area, text, category, time, language, location, latitude, longitude} = draft.form;
          const legacyPin = latitude && longitude
            ? {latitude: Number(latitude), longitude: Number(longitude)} : null;
          setForm({...emptyForm, area, text, category: issueCategories.includes(category) ? category : '', time, language, location: location ?? legacyPin});
          setEvidence(draft.evidence || null);
          if (fileInput.current) fileInput.current.value = '';
          setSuggestion(null);
          
          setError(null);
        }
        setDraftStatus(draft ? 'loaded' : 'missing');
      }
    } catch {
      setDraftStatus('failed');
    } finally {
      setAction(null);
    }
  }
  const fileInput = useRef(null);
  const receiptHeading = useRef(null);
  const suggestionFeedback = useRef(null);
  const suggestedCategory = suggestion?.category;
  const busy = action !== null;
  const number = new Intl.NumberFormat(language === 'bn' ? 'bn-BD' : 'en-GB');
  const report = t.homeReport;
  const detectedLanguage = form.text.trim() ? detectComplaintLanguage(form.text) : '';
  const complaintLanguage = form.language || detectedLanguage || (language === 'bn' ? 'Bangla' : 'English');
  const normalizedMobile = form.mobile.replace(/[০-৯]/g, digit => String(digit.charCodeAt(0) - 2534)).replace(/[\s()-]/g, '');
  const nationalMobile = /^1[3-9][0-9]{8}$/.test(normalizedMobile) ? '0' + normalizedMobile : normalizedMobile;
  const validMobile = mobileFormat.test(nationalMobile);

  useEffect(() => { if (receipt) receiptHeading.current?.focus(); }, [receipt]);
  useEffect(() => {
    if (suggestedCategory) suggestionFeedback.current?.scrollIntoView({block: 'nearest'});
  }, [suggestedCategory]);

  function change(event) {
    const {name, value} = event.target;
    setForm(current => ({...current, [name]: value, ...(name === 'area' ? {location: null} : {}),
      ...(name === 'text' ? {category: ''} : {})}));
    setError(null);
    if (name === 'category') {
      setSuggestion(null);
    } else if (name === 'text' || name === 'language') {
      setSuggestion(null);
    }
  }

  async function getSuggestion() {
    if (isPreview || busy) return;
    const {category} = form;
    const text = form.text.trim();
    if (text.length < complaintMinimumLength) {
      if (category) setSuggestion({category});
      else setError('shortReport');
      return;
    }
    setError(null);
    setAction('suggest');
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 20000);
    try {
      const analysis = await request('/analyze', {
        method: 'POST',
        body: JSON.stringify({text, language: complaintLanguage, category: category || null}),
        signal: controller.signal,
      });
      setSuggestion({category: analysis.category, analysis});
      if (issueCategories.includes(analysis.category)) setForm(current => ({...current, category: analysis.category}));
    } catch (failure) {
      setSuggestion(null);
      setError(failure);
    } finally {
      clearTimeout(timeout);
      setAction(null);
    }
  }

  async function submit(event) {
    event.preventDefault();
    if (isPreview || busy || checkingSession) return;
    const {area, text, location} = form;
    if (text.trim().length < complaintMinimumLength) {
      setError('shortReport');
      return;
    }
    if (!location) {
      setError('dhakaOnly');
      return;
    }
    const date = form.time ? new Date(form.time) : null;
    if (date && (Number.isNaN(date.getTime()) || date.getTime() > Date.now())) {
      setError('invalidTime');
      return;
    }
    if ((!session || form.mobile.trim()) && !validMobile) {
      setError('mobileError');
      return;
    }
    if (evidence && !validPhoto(evidence)) {
      setError('evidenceError');
      return;
    }
    setAction('submit');
    setError(null);
    try {
      const title = text.trim().replace(/\s+/gu, ' ').slice(0, 120);
      const fallbackArea = location ? report.pinnedArea : report.unspecifiedArea;
      const complaint = JSON.stringify({
        title, area: area.trim().length >= 2 ? area.trim() : fallbackArea, text: text.trim(),
        ...(date ? {occurred_at: date.toISOString()} : {}), language: complaintLanguage, category: form.category || null,
        latitude: location?.latitude ?? null,
        longitude: location?.longitude ?? null,
        ...(validMobile ? {mobile: nationalMobile} : {}),
      });
      const body = evidence ? new FormData() : complaint;
      if (evidence) {
        body.append('complaint', complaint);
        body.append('file', evidence);
      }
      const result = await request(evidence ? '/complaints/with-evidence' : '/complaints', {method: 'POST', body});
      if (!result?.id || !result?.tracking_key) throw new Error('Missing receipt');
      void draftRequest('delete', draftKey).catch(() => {});
      setDraftStatus('');
      setReceipt({id: result.id, tracking_key: result.tracking_key, analysis: result.analysis, evidence: result.evidence});
      setEvidence(null);
      setForm(emptyForm);
      setSuggestion(null);
      
    } catch (problem) {
      if (problem.message === 'A Bangladesh mobile number is required for guest complaints') {
        onExpired();
        setError('mobileError');
      } else setError(problem);
    } finally {
      setAction(null);
    }
  }

  if (receipt) return <div className="citizen-receipt">
    <CardHeader Icon={CheckCircle2} title={t.success} intro={t.savePrompt} headingRef={receiptHeading}/>
    {receipt.evidence && <p className="citizen-receipt-attachment" role="status">{report.evidenceAdded}</p>}
    <dl>
      <div><dt>{t.reportId}</dt><dd><code>{receipt.id}</code></dd></div>
      <div><dt>{t.trackingKey}</dt><dd><code>{receipt.tracking_key}</code></dd></div>
    </dl>
    <button type="button" className="citizen-button citizen-submit" onClick={() => {
      const {id, tracking_key} = receipt;
      const url = URL.createObjectURL(new Blob([JSON.stringify({id, tracking_key}, null, 2)], {type: 'application/json'}));
      const link = document.createElement('a');
      link.href = url;
      link.download = 'civicai-tracking.json';
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    }}><Download size={18} aria-hidden="true"/>{t.saveReceipt}</button>
    <div className="citizen-receipt-links">
      <button type="button" className="citizen-text-button" onClick={() => onTrack(receipt)}>{t.trackLink}<ArrowRight size={16} aria-hidden="true"/></button>
      <button type="button" className="citizen-text-button" onClick={() => setReceipt(null)}>{t.newReport}</button>
    </div>
    {receipt.analysis && <TriageSuggestion result={receipt.analysis} t={t} language={language} number={number}/>}
  </div>;

  return <>
    <CardHeader Icon={ClipboardList} title={t.formTitle} intro={t.formIntro}/>
    {!session && !checkingSession && <p className="citizen-guest-note">
      <Info size={16} aria-hidden="true"/><span><strong>{report.guestLabel}.</strong> {report.guestInfo}</span>
    </p>}
    <form className="citizen-form" onSubmit={submit}>
      {!isPreview && <div className="citizen-receipt-links">
        <button type="button" className="citizen-text-button" disabled={busy || checkingSession} onClick={() => manageDraft('put')}>{draftWords.save}</button>
        <button type="button" className="citizen-text-button" disabled={busy || checkingSession} onClick={() => manageDraft('get')}>{draftWords.load}</button>
        <button type="button" className="citizen-text-button" disabled={busy || checkingSession} onClick={() => manageDraft('delete')}>{draftWords.remove}</button>
      </div>}
      {!isPreview && <small>{draftWords.help}</small>}
      {draftStatus && <small role="status">{draftWords[draftStatus]}</small>}
      <div className="citizen-description">
        <label>{t.complaintCategory}
          <select name="category" value={form.category} onChange={change} disabled={busy}>
            <option value="">{language==='bn'?'বর্ণনা থেকে নির্ধারণ করুন':'Detect from description'}</option>
            {t.issues.map(([label], index) => <option key={issueCategories[index]} value={issueCategories[index]}>{label}</option>)}
          </select>
        </label>
        
        <label htmlFor="complaint-description">{t.details}</label>
        <div className="citizen-description-box">
          <textarea id="complaint-description" name="text" value={form.text} onChange={change}
            placeholder={t.detailsPlaceholder} minLength={complaintMinimumLength} maxLength={1000} rows={2} required disabled={busy}/>
          <div className="citizen-description-tools">
            <button className="citizen-ai-chip" type="button" onClick={getSuggestion}
              disabled={busy || isPreview} aria-controls="complaint-suggestion">
              <Bot size={14} aria-hidden="true"/>{action === 'suggest' ? report.suggestionPending : report.detailsAnalysis}
            </button>
            <small className="citizen-counter">{number.format(form.text.length)} / {number.format(1000)}</small>
          </div>
        </div>
        <div className="citizen-suggestion-feedback" id="complaint-suggestion" ref={suggestionFeedback} aria-live="polite">
          {suggestion && <TriageSuggestion category={suggestedCategory} guidance={report.categoryAdvice[suggestedCategory]}
            result={suggestion.analysis} t={t} language={language} number={number}/>}
        </div>
      </div>
      {!checkingSession && <label className="citizen-mobile-field">{report.mobile} <span className="citizen-field-qualifier">({session ? t.optional : report.required})</span>
        <span className="citizen-phone-control">
          <span className="citizen-phone-prefix" aria-hidden="true"><span className="citizen-flag"/> +880</span>
          <input name="mobile" type="tel" inputMode="tel" autoComplete="tel-national" value={form.mobile}
            onChange={change} placeholder="01XXXXXXXXX" maxLength={32} required={!session} disabled={busy}
            aria-invalid={error === 'mobileError' || undefined} aria-describedby="guest-mobile-note"/>
          {validMobile && <span className="citizen-ai-chip"><CheckCircle2 size={14} aria-hidden="true"/>{report.mobileFormat}</span>}
        </span>
        <small id="guest-mobile-note">{report.mobilePrivacy}</small>
      </label>}
      <div className="citizen-evidence-field">
        <label className="citizen-evidence-control">
          <Paperclip size={17} aria-hidden="true"/><span>{evidence?.name || report.evidence} {!evidence && <span className="citizen-field-qualifier">({t.optional})</span>}</span>
          <input ref={fileInput} type="file" accept={photoAccept} disabled={busy || isPreview}
            aria-label={report.evidence} aria-describedby="evidence-help" onChange={event => {
              const file = event.target.files[0];
              setEvidence(file || null);
              setError(file && !validPhoto(file) ? 'evidenceError' : null);
            }}/>
        </label>
        {evidence && <button type="button" className="citizen-remove-evidence" aria-label={report.removeEvidence}
          disabled={busy} onClick={() => { fileInput.current.value = ''; setEvidence(null); setError(null); }}>
          <X size={17} aria-hidden="true"/>
        </button>}
        <small id="evidence-help">{report.evidenceHelp}</small>
      </div>
      <ComplaintLocation t={t} language={language} area={form.area} onChange={change}
        location={form.location} onLocation={(location, address) => setForm(current => ({...current, location, area: address ?? current.area}))} disabled={busy}/>
      <details className="citizen-optional">
        <summary>{t.extra}<span>{t.optional}</span></summary>
        <div className="citizen-form-row">
          <label>{t.time}
            <input name="time" type="datetime-local" value={form.time} onChange={change} disabled={busy}/>
            <small>{t.timeHint}</small>
          </label>
          <label>{t.complaintLanguage}
            <select name="language" value={form.language} onChange={change} disabled={busy}>
              <option value="">{detectedLanguage ? `${t.languageNames[detectedLanguage]} · ${report.detectedLanguage}` : report.autoLanguage}</option>
              {languages.map(value => <option key={value} value={value}>{t.languageNames[value]}</option>)}
            </select>
          </label>
        </div>
      </details>
      {error && <p className="citizen-error" role="alert">{error === 'dhakaOnly' ? (language === 'bn' ? 'শুধু ঢাকা জেলার অভিযোগ গ্রহণ করা হয়। মানচিত্রে ঢাকা জেলার স্থান নির্বাচন করুন।' : 'Only complaints within Dhaka district are accepted. Select a Dhaka map pin.') : typeof error === 'string' ? report[error] || t[error] : (evidence && evidenceFeedback(error, language)) || errorCopy(t, error, 'report')}</p>}
      <button className="citizen-button citizen-submit" type="submit" value="submit" disabled={busy || isPreview || checkingSession}>
        <Sparkles size={18} aria-hidden="true"/><span>{action === 'submit' ? (evidence ? report.uploading : t.sending) : report.submit}</span>
      </button>
    </form>
    {!session && !checkingSession && <button className="citizen-report-account" type="button" onClick={onSignIn} disabled={isPreview}>
      <UserRound size={16} aria-hidden="true"/>{report.accountHelp}<ArrowRight size={15} aria-hidden="true"/>
    </button>}
  </>;
}

function TriageSuggestion({result, category = result?.category, guidance, t, language, number}) {
  const translate = message => translateWorkspace(language, message);
  const action = result?.suggested_action?.[language === 'bn' ? 'bn' : 'en'] || guidance;
  return <section className="citizen-triage">
    <h3>{t.suggestion}</h3>
    <dl>
      <div><dt>{translate('Category')}</dt><dd>{translate(category)}</dd></div>
      {result && <>
        <div><dt>{translate('Priority')}</dt><dd>{translate(result.priority)}</dd></div>
        <div><dt>{translate('Priority score')}</dt><dd>{number.format(result.score)} / {number.format(100)}</dd></div>
      </>}
    </dl>
    {result?.department && <p>{result.department[language==='bn'?'bn':'en']}</p>}
    {result?.summary && <p>{result.summary}</p>}
    {result?.emergency && <strong>{language==='bn'?'জরুরি পর্যালোচনা':'Emergency review'}</strong>}
    {action && <p>{action}</p>}
    {result && <>
      <details>
        <summary>{t.explanation}</summary>
        <ul>
          {result.breakdown.map(step => {
            const label = step.label.startsWith('Trained severity: ')
              ? translateWorkspace(language, 'Trained severity: {severity}', {severity: translate(step.label.slice(18))})
              : translate(step.label);
            return <li key={step.label}><span>{label}</span><strong>+{number.format(step.points)}</strong></li>;
          })}
        </ul>
        <p>{translate(result.method)}</p>
      </details>
      <p>{t.humanReview}</p>
    </>}
  </section>;
}

function OwnedTracking({t, language, ticketId, session, checkingSession, onSignIn}) {
  const [item, setItem] = useState(null);
  const [error, setError] = useState(null);
  useEffect(() => {
    setItem(null);
    setError(null);
    if (!session || !/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(ticketId)) return;
    const controller = new AbortController();
    request('/auth/me/complaints/' + encodeURIComponent(ticketId), {signal: controller.signal})
      .then(result => { if (!controller.signal.aborted) setItem(result); })
      .catch(problem => { if (!controller.signal.aborted) setError(problem); });
    return () => controller.abort();
  }, [ticketId, session]);

  if (checkingSession) return <p role="status">{t.auth.wait}</p>;
  if (!session) return <div className="citizen-form"><p>{language === 'bn'
    ? 'অভিযোগের সর্বশেষ অবস্থা দেখতে নিবন্ধিত অ্যাকাউন্টে লগইন করুন।'
    : 'Sign in with the registered account to see this complaint’s latest status.'}</p>
    <button type="button" className="citizen-button" onClick={onSignIn}>{t.signIn}</button></div>;
  if (error || !/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(ticketId))
    return <p className="citizen-error" role="alert">{t.trackMissing}</p>;
  if (!item) return <p role="status">{t.auth.wait}</p>;
  return <section className="citizen-tracking-result" aria-live="polite">
    <p>{t.latestStatus}</p>
    <h2>{t.status[item.status] || item.status}</h2>
    <p><FileText size={16} aria-hidden="true"/>{item.title}</p>
    <p><MapPin size={16} aria-hidden="true"/>{item.area}</p>
  </section>;
}

function TrackingForm({t, receipt}) {
  const [id, setId] = useState(receipt?.id || '');
  const [key, setKey] = useState(receipt?.tracking_key || '');
  const [item, setItem] = useState(null);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);

  async function submit(event) {
    event.preventDefault();
    if (isPreview || busy) return;
    if (!id.trim() || !key.trim()) {
      setError({status: 422});
      return;
    }
    setBusy(true);
    setItem(null);
    setError(null);
    try {
      setItem(await request('/track/' + encodeURIComponent(id.trim()), {
        method: 'POST', body: JSON.stringify({tracking_key: key.trim()}),
      }));
    } catch (problem) {
      setError(problem);
    } finally {
      setBusy(false);
    }
  }

  return <form className="citizen-form" onSubmit={submit}>
    <label>{t.reportId}<input value={id} onChange={event => {setId(event.target.value); setItem(null); setError(null);}} required maxLength={128} disabled={busy} autoComplete="off"/></label>
    <label>{t.trackingKey}<input type="password" value={key} onChange={event => {setKey(event.target.value); setItem(null); setError(null);}} required maxLength={128} disabled={busy} autoComplete="off"/></label>
    {error && <p className="citizen-error" role="alert">{errorCopy(t, error, 'track')}</p>}
    <button type="submit" className="citizen-button citizen-submit" disabled={busy || isPreview}><span>{busy ? t.checking : t.trackButton}</span><ArrowRight size={19} aria-hidden="true"/></button>
    {item && <section className="citizen-tracking-result" aria-live="polite">
      <p>{t.latestStatus}</p>
      <h2>{t.status[item.status] || item.status}</h2>
      {item.title && <p><FileText size={16} aria-hidden="true"/>{item.title}</p>}
      {item.area && <p><MapPin size={16} aria-hidden="true"/>{item.area}</p>}
    </section>}
  </form>;
}

function CitizenProfile({t, language, session, onSignOut, onExpired}) {
  const [items, setItems] = useState(null);
  const [error, setError] = useState(null);
  const [attempt, setAttempt] = useState(0);
  const [activeTicket, setActiveTicket] = useState(null);
  const [updates, setUpdates] = useState([]);
  const words = language === 'bn' ? {
    updates: 'সাম্প্রতিক হালনাগাদ', reply: 'পর্যালোচনা দলের উত্তর', noUpdates: 'নতুন কোনো হালনাগাদ নেই।',
  } : {updates: 'Recent updates', reply: 'Reply from the review team', noUpdates: 'No updates yet.'};

  const updateLabels = language === 'bn'
    ? {assigned: 'কর্মকর্তাকে বরাদ্দ দেওয়া হয়েছে', information_requested: 'আরও তথ্য চাওয়া হয়েছে'}
    : {assigned: 'Assigned to an officer', information_requested: 'More information requested'};

  useEffect(() => {
    const controller = new AbortController();
    let running = false;
    async function refresh() {
      if (running || document.visibilityState === 'hidden') return;
      running = true;
      try {
        const [reports, activity] = await Promise.all([
          request('/auth/me/complaints', {signal: controller.signal}),
          request('/auth/me/updates', {signal: controller.signal}),
        ]);
        if (!controller.signal.aborted) {
          setItems(reports);
          setUpdates(activity);
          setError(null);
        }
      } catch (error) {
        if (!controller.signal.aborted) setError(error);
      } finally {
        running = false;
      }
    }
    refresh();
    const timer = window.setInterval(refresh, 20000);
    document.addEventListener('visibilitychange', refresh);
    return () => {
      controller.abort();
      window.clearInterval(timer);
      document.removeEventListener('visibilitychange', refresh);
    };
  }, [attempt]);

  const dateFormat = new Intl.DateTimeFormat(language === 'bn' ? 'bn-BD' : 'en-GB', {
    dateStyle: 'medium', timeZone: 'Asia/Dhaka',
  });

  return <>
    <div className="citizen-profile-actions">
      <dl className="citizen-profile-contact">
        {session.name && <div><dt>{t.auth.name}</dt><dd>{session.name}</dd></div>}
        <div><dt>{t.auth.email}</dt><dd>{session.email}</dd></div>
        {session.mobile && <div><dt>{t.homeReport.mobile}</dt><dd>{session.mobile}</dd></div>}
      </dl>
      <div className="citizen-profile-links">
        {session.role === 'admin' && <a className="citizen-text-button" href="#admin">{t.workspace}</a>}
        <button className="citizen-text-button" type="button" onClick={onSignOut}>{t.signOut}</button>
      </div>
    </div>
    <section className="citizen-profile-complaints">
      <h2>{t.profile.complaints}</h2>
      {error ? <>
        <p className="citizen-error" role="alert">{error.status === 401 ? t.auth.expired : errorCopy(t, error)}</p>
        <button type="button" className="citizen-text-button" onClick={() => {
          if (error.status === 401) onExpired();
          else {
            setError(null);
            setAttempt(value => value + 1);
          }
        }}>{error.status === 401 ? t.signIn : t.profile.retry}</button>
      </> : items === null ? <p role="status">{t.auth.wait}</p> : items.length === 0
        ? <p>{t.profile.empty}</p>
        : <ul className="citizen-profile-list">
          {items.map(item => <li key={item.id}>
            <div><button type="button" className="ticket-list-button" aria-pressed={activeTicket === item.id}
              onClick={() => setActiveTicket(current => current === item.id ? null : item.id)}>{item.title}</button>
              <small>{item.area} · <time dateTime={item.created_at}>{dateFormat.format(new Date(item.created_at))}</time></small>
            </div>
            <span>{t.status[item.status] || item.status}</span>
          </li>)}
        </ul>}
      {activeTicket && <TicketActivity key={activeTicket} id={activeTicket} language={language}/>}
      <a className="citizen-text-button" href="#report">{t.report}<ArrowRight size={16} aria-hidden="true"/></a>
    </section>
    {!error && items !== null && <section className="citizen-profile-complaints">
      <h2>{words.updates}</h2>
      {updates.length ? <ul className="citizen-profile-list" aria-live="polite">
        {updates.map(entry => <li key={entry.kind + entry.id}>
          <div><button type="button" className="ticket-list-button"
            onClick={() => setActiveTicket(entry.ticket_id)}>{entry.title}</button>
            <small>{entry.kind === 'reply' ? words.reply : updateLabels[entry.kind] || t.status[entry.kind]}</small></div>
          <time dateTime={entry.created_at}>{dateFormat.format(new Date(entry.created_at))}</time>
        </li>)}
      </ul> : <p>{words.noUpdates}</p>}
    </section>}
    {session.role === 'citizen' && <RecoveryCode t={t} language={language}/>}
  </>;
}

function AccountDialog({t, language, onClose, onLogin}) {
  const dialog = useRef(null);
  useEffect(() => { dialog.current?.showModal(); }, []);

  return <dialog ref={dialog} className="citizen-dialog citizen-card" onClose={onClose} aria-labelledby="citizen-account-heading">
    <button type="button" className="citizen-close" aria-label={t.auth.close} onClick={() => dialog.current.close()}>
      <X size={22} aria-hidden="true"/>
    </button>
    <span className="citizen-card-icon"><UserRound size={22} aria-hidden="true"/></span>
    <AccountForm t={t} onLogin={onLogin}
      forgot={<a className="citizen-text-button" href="#forgot-password" onClick={() => dialog.current.close()}>
        {recoveryLabel(language, 'forgot')}
      </a>}/>
  </dialog>;
}

function AccountForm({t, admin = false, onLogin, forgot}) {
  const [register, setRegister] = useState(false);
  const [busy, setBusy] = useState(false);
  const [detail, setDetail] = useState(null);
  const [created, setCreated] = useState(false);
  const [pending, setPending] = useState(null);
  const [resent, setResent] = useState(false);
  const [fieldErrors, setFieldErrors] = useState({});
  const fieldErrorId = useId();
  const heading = admin ? t.auth.adminSignIn : pending ? t.auth.verifyEmail : register ? t.auth.register : t.auth.signIn;
  const signingUp = register && !pending;

  function errorAttributes(field) {
    return fieldErrors[field] ? {'aria-invalid': true, 'aria-describedby': fieldErrorId + field} : {};
  }

  function fieldMessage(field) {
    return fieldErrors[field] && <span className="citizen-error citizen-field-error" id={fieldErrorId + field} role="alert">
      {t.auth.registrationErrors[fieldErrors[field]]}
    </span>;
  }

  async function submit(event) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    setBusy(true);
    setDetail(null);
    setFieldErrors({});
    setCreated(false);
    try {
      if (pending) {
        const code = String(fields.get('code')).replace(/[০-৯]/g, digit => String(digit.charCodeAt(0) - 2534));
        await request('/auth/verify-email', {
          method: 'POST',
          body: JSON.stringify({email: pending.email, challenge: pending.challenge, code}),
        });
        setPending(null);
        setRegister(false);
        setCreated(true);
        return;
      }
      const identifier = String(fields.get('identifier')).trim();
      if (register && (!/^[a-z0-9](?:[a-z0-9._%+-]*[a-z0-9])?@gmail\.com$/i.test(identifier) || identifier.includes('..'))) {
        setFieldErrors({identifier: 'email'});
        return;
      }
      if (register && hasLocalEmailPreview && !identifier.toLowerCase().endsWith('@example.org')) {
        setDetail({message: 'Preview requires an example.org address'});
        return;
      }
      const credentials = {password: fields.get('password')};
      if (admin || register || identifier.includes('@')) credentials.email = identifier;
      else credentials.mobile = identifier;
      if (register) {
        credentials.name = String(fields.get('name')).trim();
        credentials.mobile = String(fields.get('mobile')).trim();
      }
      const path = admin ? '/auth/admin/login' : register ? '/auth/register' : '/auth/login';
      const account = await request(path, {method: 'POST', body: JSON.stringify(credentials)});
      if (!admin && account.verification_required) setPending(account);
      else onLogin(account);
    } catch (problem) {
      if (signingUp && problem.status === 422 && Array.isArray(problem.fields)) {
        const errors = {};
        for (const {field, type} of problem.fields) {
          const key = field?.split('.').at(-1);
          if (key === 'name') errors.name = type === 'string_too_long' ? 'nameTooLong' : 'name';
          if (key === 'mobile') errors.mobile = 'mobile';
          if (key === 'email') errors.identifier = type === 'string_too_long' ? 'emailTooLong' : 'email';
          if (key === 'password') errors.password = type === 'string_too_long' ? 'passwordTooLong' : 'passwordTooShort';
        }
        if (Object.keys(errors).length) {
          setFieldErrors(errors);
          return;
        }
      }
      setDetail(problem);
    } finally {
      setBusy(false);
    }
  }

  async function resend() {
    setBusy(true);
    setDetail(null);
    setResent(false);
    try {
      const verification = await request('/auth/resend-verification', {
        method: 'POST',
        body: JSON.stringify({email: pending.email, challenge: pending.challenge}),
      });
      setPending(verification);
      setResent(true);
    } catch (problem) {
      setDetail(problem);
    } finally {
      setBusy(false);
    }
  }

  function message() {
    if (pending && detail.status === 410) return t.auth.verificationRestart;
    if (pending && detail.status === 429) return t.auth.verificationWait;
    if (register && !pending && detail.status === 409) return t.auth.registrationConflict;
    if (detail.message === 'Preview requires an example.org address') return t.auth.previewEmailHelp;
    if (pending && [400, 422].includes(detail.status)) return t.auth.invalidCode;
    if (pending && detail.status === 409) return t.auth.identifierInUse;
    if ((pending || register) && detail.status === 503) return t.auth.verificationUnavailable;
    if (register && detail.status === 422) return t.auth.invalidRegistration;
    if (!admin && detail.status === 422) return t.auth.invalidCitizenLogin;
    return errorCopy(t, detail, 'auth');
  }

  return <>
    {!admin && <h2 id="citizen-account-heading">{heading}</h2>}
    <form key={pending?.challenge ?? (register ? 'register' : 'login')} className="citizen-form" noValidate={signingUp}
      onSubmit={submit} onInput={event => {
        const field = event.target.name;
        if (fieldErrors[field]) setFieldErrors(current => ({...current, [field]: undefined}));
      }}>
      {pending ? <>
        <p>{t.auth.codeSent} <strong>{pending.email}</strong></p>
        <p>{t.auth.deliveryHelp}</p>
        {resent && <p role="status">{t.auth.codeResent}</p>}
        <label>{t.auth.emailCode}
          <input name="code" inputMode="numeric" autoComplete="one-time-code" pattern="[0-9০-৯]{6}" required maxLength={6} disabled={busy}/>
        </label>
      </> : <>
        {register && <>
          <label>{t.auth.name}<input name="name" autoComplete="name" required minLength={2} maxLength={100} disabled={busy}
            {...errorAttributes('name')}/>{fieldMessage('name')}</label>
          <label>{t.homeReport.mobile}<input name="mobile" type="tel" inputMode="tel" autoComplete="tel"
            placeholder="01XXXXXXXXX" required maxLength={32} disabled={busy}
            {...errorAttributes('mobile')}/>{fieldMessage('mobile')}</label>
        </>}
        <label>{admin || register ? t.auth.email : t.auth.emailOrMobile}
          <input name="identifier" type={admin || register ? 'email' : 'text'} autoComplete={register ? 'email' : 'username'}
            pattern={register ? '[a-zA-Z0-9][a-zA-Z0-9._%+\\-]*@gmail\\.com' : undefined}
            autoCapitalize="none" spellCheck={false} required maxLength={254} disabled={busy}
            {...errorAttributes('identifier')}/>
          {fieldMessage('identifier')}
        </label>
        <label>{t.auth.password}
          <input name="password" type="password" autoComplete={register ? 'new-password' : 'current-password'} minLength={10} maxLength={128} required disabled={busy}
            {...errorAttributes('password')}/>
          {fieldErrors.password ? fieldMessage('password') : register && <small>{t.auth.passwordHint}</small>}
        </label>
      </>}
      {hasLocalEmailPreview && (register || pending) && <p>
        {t.auth.previewEmailHelp}{' '}
        <a className="citizen-text-button" href="/preview-inbox" target="_blank" rel="noreferrer">{t.auth.previewInbox}</a>
      </p>}
      {created && <p role="status">{t.auth.emailVerified}</p>}
      {detail && <p className="citizen-error" role="alert">{message()}</p>}
      <button type="submit" className="citizen-button citizen-submit" disabled={busy}>
        {busy ? t.auth.wait : heading}<ArrowRight size={18} aria-hidden="true"/>
      </button>
    </form>
    {!admin && <div className="citizen-account-actions">
      {pending && <button type="button" className="citizen-text-button" disabled={busy} onClick={resend}>
        {t.auth.resendCode}
      </button>}
      <button type="button" className="citizen-text-button" disabled={busy} onClick={() => {
        if (pending) setPending(null);
        else setRegister(!register);
        setResent(false);
        setDetail(null);
        setFieldErrors({});
        setCreated(false);
      }}>
        {pending ? t.auth.verificationBack : register ? t.auth.signIn : t.auth.register}
      </button>
      {(!register || detail?.status === 409) && !pending && forgot}
    </div>}
  </>;
}
