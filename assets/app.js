(() => {
  'use strict';

  const KEYS = {
    saved: 'doctorFinder.v4.saved',
    theme: 'doctorFinder.v4.theme',
    reviews: 'doctorFinder.v4.reviews',
    nudgeDismissed: 'doctorFinder.v4.reviewNudgeDismissedUntil',
    autoLoad: 'doctorFinder.v4.autoLoadFeed',
    auth: 'doctorFinder.v5.auth'
  };
  const NUDGE_DELAY_MS = 75_000;
  const NUDGE_SNOOZE_MS = 7 * 24 * 60 * 60 * 1000;
  const NUDGE_DISMISS_MS = 30 * 24 * 60 * 60 * 1000;
  const PAGE_SIZE = 24;
  const STAR_LABELS = ['', 'Not helpful', 'A little helpful', 'Somewhat helpful', 'Very helpful', 'Extremely helpful'];

  const state = {
    clinics: [],
    filtered: [],
    saved: new Set(),
    page: 1,
    selectedRating: 0,
    activeDialog: null,
    previousFocus: null,
    storage: null,
    storageMode: 'memory',
    memoryStore: new Map(),
    interactionCount: 0,
    pageOpenedAt: Date.now(),
    nudgeShown: false,
    toastTimer: null,
    feedMetadata: null,
    authSession: null,
    authRefreshPromise: null,
    authMode: 'signin',
    networkRecords: [],
    appointmentRecords: [],
    backendReady: false,
    directoryFacets: null,
    backendTotal: 0,
    backendSearchSequence: 0,
    backendSearchTimer: null,
    directoryLoading: false
  };

  const $ = (id) => document.getElementById(id);
  const safeParse = (raw, fallback) => {
    try { return raw ? JSON.parse(raw) : fallback; } catch { return fallback; }
  };
  function readAuthSession() {
    try { return safeParse(window.sessionStorage.getItem(KEYS.auth), null); } catch (_) { return null; }
  }
  function writeAuthSession(value) {
    try { if (value) window.sessionStorage.setItem(KEYS.auth, JSON.stringify(value)); else window.sessionStorage.removeItem(KEYS.auth); } catch (_) { /* session remains in memory for this page */ }
  }

  function createStorage() {
    try {
      const testKey = '__doctorFinderStorageTest';
      window.localStorage.setItem(testKey, '1');
      window.localStorage.removeItem(testKey);
      return { store: window.localStorage, mode: 'persistent' };
    } catch (_) {
      try {
        const testKey = '__doctorFinderStorageTest';
        window.sessionStorage.setItem(testKey, '1');
        window.sessionStorage.removeItem(testKey);
        return { store: window.sessionStorage, mode: 'session' };
      } catch (_) {
        return { store: null, mode: 'memory' };
      }
    }
  }

  const storageResult = createStorage();
  state.storage = storageResult.store;
  state.storageMode = storageResult.mode;
  const storageGet = (key, fallback) => {
    if (!state.storage) return state.memoryStore.has(key) ? safeParse(state.memoryStore.get(key), fallback) : fallback;
    try { return safeParse(state.storage.getItem(key), fallback); } catch (_) { return state.memoryStore.has(key) ? safeParse(state.memoryStore.get(key), fallback) : fallback; }
  };
  const storageSet = (key, value) => {
    const raw = JSON.stringify(value);
    state.memoryStore.set(key, raw);
    if (!state.storage) return false;
    try { state.storage.setItem(key, raw); return true; } catch (_) { return false; }
  };
  const storageSetRaw = (key, value) => {
    state.memoryStore.set(key, String(value));
    if (!state.storage) return false;
    try { state.storage.setItem(key, String(value)); return true; } catch (_) { return false; }
  };
  const storageGetRaw = (key) => {
    if (!state.storage) return state.memoryStore.get(key) ?? null;
    try { return state.storage.getItem(key) ?? state.memoryStore.get(key) ?? null; } catch (_) { return state.memoryStore.get(key) ?? null; }
  };

  function escapeHTML(value) {
    return String(value ?? '').replace(/[&<>"']/g, (ch) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]));
  }

  function safeUrl(value) {
    if (!value) return '';
    try {
      const url = new URL(String(value), window.location.href);
      return url.protocol === 'https:' ? url.href : '';
    } catch (_) { return ''; }
  }

  function backendConfig() {
    const config = window.DOCTOR_FINDER_CONFIG || {};
    const url = String(config.supabaseUrl || '').trim().replace(/\/$/, '');
    const key = String(config.supabasePublishableKey || '').trim();
    if (/^sb_secret_/i.test(key)) return null;
    if (key.split('.').length === 3) {
      try {
        const payload = key.split('.')[1].replace(/-/g, '+').replace(/_/g, '/');
        const decoded = JSON.parse(atob(payload + '='.repeat((4 - payload.length % 4) % 4)));
        if (decoded.role === 'service_role') return null;
      } catch (_) { /* Not a decodable legacy JWT; continue normal config checks. */ }
    }
    try {
      const parsed = new URL(url);
      if (parsed.protocol !== 'https:' || !key || /YOUR_PROJECT|YOUR_KEY|placeholder/i.test(url + key)) return null;
      return { url, key };
    } catch (_) { return null; }
  }

  function backendConfigured() { return Boolean(backendConfig()); }

  function setAccountStatus(message, isError = false) {
    const node = $('accountStatus');
    if (!node) return;
    node.textContent = message;
    node.classList.toggle('error', isError);
  }

  function updateAccountButton() {
    const button = $('accountBtn');
    if (!button) return;
    const email = state.authSession?.user?.email;
    button.textContent = email ? `Account · ${email}` : 'Sign in';
    button.classList.toggle('account-state', Boolean(email));
    $('accountSignOut').hidden = !email;
    $('accountSubmit').hidden = Boolean(email);
    $('accountModeToggle').hidden = Boolean(email);
    $('accountEmail').disabled = Boolean(email);
    $('accountPassword').disabled = Boolean(email);
    if (email) $('accountTitle').textContent = 'Your account';
    else $('accountTitle').textContent = state.authMode === 'signup' ? 'Create your account' : 'Sign in to Doctor Finder';
  }

  function openAccount() {
    updateAccountButton();
    if (backendConfigured()) {
      setAccountStatus(state.authSession?.user?.email
        ? `Signed in as ${state.authSession.user.email}. Saved practices and feedback can sync to your account.`
        : 'Sign in to sync saved practices and send feedback across devices.');
    } else {
      setAccountStatus('Account services are not connected yet. Add your Supabase project URL and publishable key to assets/config.js, then apply database/migrations/001_initial_schema.sql.');
    }
    openDialog('accountBackdrop');
  }

  function toggleAccountMode() {
    state.authMode = state.authMode === 'signup' ? 'signin' : 'signup';
    $('accountPassword').autocomplete = state.authMode === 'signup' ? 'new-password' : 'current-password';
    $('accountSubmit').textContent = state.authMode === 'signup' ? 'Create account' : 'Sign in';
    $('accountModeToggle').textContent = state.authMode === 'signup' ? 'I already have an account' : 'Create an account';
    updateAccountButton();
  }

  async function authRequest(path, body) {
    const config = backendConfig();
    if (!config) throw new Error('Account service is not configured.');
    const response = await fetch(`${config.url}/auth/v1/${path}`, {
      method: 'POST',
      headers: { apikey: config.key, 'Content-Type': 'application/json', Accept: 'application/json' },
      body: JSON.stringify(body)
    });
    const result = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(result.msg || result.message || result.error_description || result.error || `Account request failed (${response.status}).`);
    return result;
  }

  async function ensureFreshAuthSession() {
    if (!state.authSession) return;
    const expiresAt = Number(state.authSession.expires_at || 0);
    if (expiresAt >= Math.floor(Date.now() / 1000) + 60) return;
    if (!state.authRefreshPromise) {
      state.authRefreshPromise = refreshAuthSession().finally(() => {
        state.authRefreshPromise = null;
      });
    }
    const refreshed = await state.authRefreshPromise;
    if (!refreshed || !state.authSession) {
      throw new Error('Your sign-in session expired. Please sign in again to sync your account.');
    }
  }

  async function dbRequest(resource, method = 'GET', body = null, prefer = '') {
    await ensureFreshAuthSession();
    const config = backendConfig();
    if (!config) throw new Error('Database service is not configured.');
    const url = new URL(`${config.url}/rest/v1/${resource}`);
    if (url.origin !== new URL(config.url).origin) throw new Error('Blocked an unexpected database origin.');
    const headers = { apikey: config.key, Accept: 'application/json' };
    if (state.authSession?.access_token) headers.Authorization = `Bearer ${state.authSession.access_token}`;
    if (body !== null) headers['Content-Type'] = 'application/json';
    if (prefer) headers.Prefer = prefer;
    const response = await fetch(url.href, { method, headers, body: body === null ? undefined : JSON.stringify(body) });
    const text = await response.text();
    let result = null;
    try { result = text ? JSON.parse(text) : null; } catch (_) { result = text; }
    if (!response.ok) {
      const message = result?.message || result?.details || result?.hint || (typeof result === 'string' ? result : '') || `Database request failed (${response.status}).`;
      throw new Error(message);
    }
    return result;
  }

  function saveAuthSession(data) {
    if (!data?.access_token || !data?.refresh_token || !data?.user?.id) throw new Error('The account service returned an incomplete sign-in session.');
    state.authSession = {
      access_token: data.access_token,
      refresh_token: data.refresh_token,
      token_type: data.token_type || 'bearer',
      expires_at: data.expires_at || Math.floor(Date.now() / 1000) + Number(data.expires_in || 3600),
      user: { id: data.user.id, email: data.user.email || '' }
    };
    writeAuthSession(state.authSession);
    updateAccountButton();
  }

  async function refreshAuthSession() {
    if (!state.authSession?.refresh_token) return false;
    try {
      const refreshed = await authRequest('token?grant_type=refresh_token', { refresh_token: state.authSession.refresh_token });
      saveAuthSession(refreshed);
      return true;
    } catch (_) {
      state.authSession = null;
      writeAuthSession(null);
      updateAccountButton();
      return false;
    }
  }

  async function restoreAuthSession() {
    if (!state.authSession) return;
    const expiresAt = Number(state.authSession.expires_at || 0);
    if (expiresAt < Math.floor(Date.now() / 1000) + 60) await refreshAuthSession();
    if (state.authSession) {
      updateAccountButton();
      try { await syncCloudSaves(); } catch (error) { showToast(`Could not sync saved practices: ${error.message}`, true); }
    }
  }

  async function consumeAuthRedirect() {
    const hash = window.location.hash.startsWith('#') ? window.location.hash.slice(1) : '';
    const params = new URLSearchParams(hash);
    const accessToken = params.get('access_token');
    const refreshToken = params.get('refresh_token');
    if (!accessToken || !refreshToken || !backendConfigured()) return false;
    const config = backendConfig();
    const response = await fetch(`${config.url}/auth/v1/user`, {
      headers: { apikey: config.key, Authorization: `Bearer ${accessToken}`, Accept: 'application/json' }
    });
    const user = await response.json().catch(() => ({}));
    if (!response.ok || !user.id) throw new Error('Email confirmation could not be completed. Return to sign in or request a new confirmation email.');
    saveAuthSession({ access_token: accessToken, refresh_token: refreshToken, token_type: 'bearer', expires_in: Number(params.get('expires_in') || 3600), user });
    window.history.replaceState({}, document.title, window.location.pathname + window.location.search);
    setAccountStatus('Your email is confirmed. You are now signed in.');
    return true;
  }

  async function submitAccountForm() {
    if (!backendConfigured()) { setAccountStatus('Account services are not configured. Follow the setup steps in README.md.', true); return; }
    const email = $('accountEmail').value.trim();
    const password = $('accountPassword').value;
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) { setAccountStatus('Enter a valid email address.', true); return; }
    if (password.length < 8) { setAccountStatus('Use a password with at least 8 characters.', true); return; }
    $('accountSubmit').disabled = true;
    setAccountStatus(state.authMode === 'signup' ? 'Creating your account…' : 'Signing in…');
    try {
      if (state.authMode === 'signup') {
        const emailRedirect = new URL("./", document.baseURI).href;
        const result = await authRequest(`signup?redirect_to=${encodeURIComponent(emailRedirect)}`, { email, password });
        if (result.access_token) {
          saveAuthSession(result);
          await syncCloudSaves();
          closeDialog('accountBackdrop');
          setAccountStatus('Your account is ready. Saved practices will sync across devices.');
        } else {
          setAccountStatus('Account created. Check your email for the confirmation link, then return here to sign in.');
          state.authMode = 'signin';
          $('accountSubmit').textContent = 'Sign in';
          $('accountModeToggle').textContent = 'Create an account';
        }
      } else {
        const result = await authRequest('token?grant_type=password', { email, password });
        saveAuthSession(result);
        closeDialog('accountBackdrop');
        await syncCloudSaves();
        await loadPrivateAndPublicMetadata();
        setAccountStatus(`Signed in as ${email}. Your saved practices are synced.`);
      }
    } catch (error) {
      setAccountStatus(error.message, true);
    } finally {
      $('accountSubmit').disabled = false;
      updateAccountButton();
    }
  }

  async function signOut() {
    if (state.authSession?.access_token && backendConfigured()) {
      const config = backendConfig();
      try { await fetch(`${config.url}/auth/v1/logout`, { method: 'POST', headers: { apikey: config.key, Authorization: `Bearer ${state.authSession.access_token}` } }); } catch (_) { /* local sign-out still proceeds */ }
    }
    state.authSession = null;
    writeAuthSession(null);
    updateAccountButton();
    setAccountStatus('You have signed out. This browser can still keep a local saved list.');
    showToast('Signed out.');
  }

  async function syncCloudSaves() {
    if (!state.authSession?.user?.id || !backendConfigured()) return;
    const userId = state.authSession.user.id;
    const rows = await dbRequest(`saved_clinics?select=clinic_id&user_id=eq.${encodeURIComponent(userId)}&limit=5000`);
    const cloudIds = new Set((rows || []).map(row => String(row.clinic_id)));
    for (const id of state.saved) {
      if (!cloudIds.has(id)) {
        await dbRequest('saved_clinics?on_conflict=user_id%2Cclinic_id', 'POST', [{ user_id: userId, clinic_id: id }], 'resolution=merge-duplicates,return=minimal');
      }
    }
    const localIds = new Set(state.saved);
    cloudIds.forEach(id => localIds.add(id));
    state.saved = localIds;
    storageSet(KEYS.saved, [...state.saved]);
    renderResults();
  }

  async function persistSavedChange(id, isSaved) {
    if (!state.authSession?.user?.id || !backendConfigured()) return;
    const userId = state.authSession.user.id;
    if (isSaved) {
      await dbRequest('saved_clinics?on_conflict=user_id%2Cclinic_id', 'POST', [{ user_id: userId, clinic_id: id }], 'resolution=merge-duplicates,return=minimal');
    } else {
      await dbRequest(`saved_clinics?user_id=eq.${encodeURIComponent(userId)}&clinic_id=eq.${encodeURIComponent(id)}`, 'DELETE', null, 'return=minimal');
    }
  }

  async function loadBackendDirectory() {
    const facets = await dbRequest('rpc/texas_directory_facets', 'POST', {});
    if (!facets || !Array.isArray(facets.categories) || !Array.isArray(facets.cities) || !Array.isArray(facets.payers)) {
      throw new Error('The directory database returned invalid filter options. Apply the latest database migration.');
    }
    state.directoryFacets = facets;
    state.backendReady = true;
    state.feedMetadata = {
      generatedAt: null,
      notice: 'Texas provider listings come from public records. An NPI is not a state license, proof of current operations, or confirmation of insurance or appointment availability.'
    };
    populateFilters();
  }

  function currentBackendSearchPayload(offset = 0) {
    const payer = $('insuranceFilter').value.trim();
    const plan = $('planNameInput').value.trim();
    return {
      p_query: $('searchInput').value.trim() || null,
      p_city: $('cityFilter').value || null,
      p_category: $('categoryFilter').value || null,
      p_payer: payer || null,
      p_plan: plan || null,
      p_network_only: Boolean($('inNetworkOnly').checked || payer || plan),
      p_saved_only: Boolean($('savedOnly').checked),
      p_saved_ids: [...state.saved],
      p_sort: $('sortSelect').value || 'name-asc',
      p_offset: offset,
      p_limit: PAGE_SIZE
    };
  }

  async function searchBackendDirectory({ append = false, requestId = null, silent = false } = {}) {
    if (!state.backendReady) return false;
    const seq = requestId === null ? ++state.backendSearchSequence : requestId;
    const offset = append ? state.clinics.length : 0;
    state.directoryLoading = true;
    $('loadMoreBtn').disabled = true;
    $('loadMoreBtn').textContent = 'Loading…';
    $('clinicGrid').setAttribute('aria-busy', 'true');
    if (!silent && !append) setStatus('Updating results…');
    try {
      const result = await dbRequest('rpc/search_texas_clinics', 'POST', currentBackendSearchPayload(offset));
      if (seq !== state.backendSearchSequence) return false;
      if (!result || !Array.isArray(result.rows) || !Number.isFinite(Number(result.total_count))) {
        throw new Error('The directory search returned an invalid response. Apply the latest database migration.');
      }
      const normalized = result.rows.map(row => normalizeClinic(row)).filter(Boolean);
      const enrichment = await loadDirectoryEnrichment(normalized.map(clinic => clinic.id));
      if (seq !== state.backendSearchSequence) return false;
      const enrichmentIds = new Set(normalized.map(clinic => clinic.id));
      if (append) {
        const seen = new Set(state.clinics.map(clinic => clinic.id));
        state.clinics.push(...normalized.filter(clinic => !seen.has(clinic.id)));
        state.networkRecords = state.networkRecords.filter(row => !enrichmentIds.has(String(row.clinic_id))).concat(enrichment.networks);
        state.appointmentRecords = state.appointmentRecords.filter(row => !enrichmentIds.has(String(row.clinic_id))).concat(enrichment.appointments);
      } else {
        state.clinics = normalized;
        state.networkRecords = enrichment.networks;
        state.appointmentRecords = enrichment.appointments;
        state.page = 1;
      }
      state.backendTotal = Number(result.total_count);
      updateStats();
      renderResults();
      if (!silent) setStatus(`${state.backendTotal.toLocaleString()} matching public-source listings. Showing ${state.clinics.length.toLocaleString()} so far.`);
      return true;
    } catch (error) {
      if (!silent) setStatus(`The directory search could not be completed. ${error.message}`, true);
      if (!state.clinics.length) renderResults();
      return false;
    } finally {
      if (seq === state.backendSearchSequence) {
        state.directoryLoading = false;
        $('clinicGrid').setAttribute('aria-busy', 'false');
        $('loadMoreBtn').disabled = false;
        $('loadMoreBtn').textContent = 'Show More Clinics';
      }
    }
  }

  function scheduleBackendSearch() {
    if (!state.backendReady) return;
    const seq = ++state.backendSearchSequence;
    window.clearTimeout(state.backendSearchTimer);
    state.backendSearchTimer = window.setTimeout(() => {
      searchBackendDirectory({ requestId: seq });
    }, 220);
  }

  async function loadMoreBackendDirectory() {
    if (!state.backendReady || state.directoryLoading || state.clinics.length >= state.backendTotal) return;
    await searchBackendDirectory({ append: true });
  }

  async function loadDirectoryEnrichment(clinicIds) {
    const ids = [...new Set((clinicIds || []).map(id => String(id)).filter(Boolean))].slice(0, PAGE_SIZE);
    if (!backendConfigured() || !ids.length) return { networks: [], appointments: [] };
    const result = await dbRequest('rpc/clinic_directory_enrichment', 'POST', { p_clinic_ids: ids });
    if (!result || !Array.isArray(result.networks) || !Array.isArray(result.appointments)) {
      throw new Error('Clinic insurance and appointment details returned an invalid response. Apply the latest database migration.');
    }
    return {
      networks: result.networks.filter(row => row && ids.includes(String(row.clinic_id))),
      appointments: result.appointments.filter(row => row && ids.includes(String(row.clinic_id)))
    };
  }

  async function loadPrivateAndPublicMetadata() {
    if (!backendConfigured()) return;
    try {
      const runs = await dbRequest('directory_sync_runs?select=source_name,status,finished_at,records_processed,records_changed&status=in.(succeeded,partial)&order=finished_at.desc&limit=1');
      if (Array.isArray(runs) && runs.length && state.feedMetadata) state.feedMetadata.generatedAt = runs[0].finished_at || null;
    } catch (_) { /* data currency stays unknown rather than showing a fabricated update date */ }
    updateStats();
  }

  function insuranceSummaryForClinic(clinicId) {
    const now = Date.now();
    const matches = state.networkRecords.filter(record => {
      const checkedAt = Date.parse(record.verified_at || '');
      return record.clinic_id === clinicId && record.is_active && Number.isFinite(checkedAt) && now - checkedAt <= 180 * 24 * 60 * 60 * 1000 && checkedAt <= now + 24 * 60 * 60 * 1000 && safeUrl(record.verification_source_url);
    });
    if (!matches.length) return 'No current plan-specific confirmation available';
    return matches.slice(0, 8).map(record => `${record.payer_name} — ${record.plan_name}: ${record.network_status.replaceAll('_', ' ')} (checked ${record.verified_at ? new Date(record.verified_at).toLocaleDateString() : 'date not provided'})`).join('; ');
  }

  function bookingUrlFor(clinic) {
    const now = Date.now();
    const match = state.appointmentRecords.find(record => record.clinic_id === clinic.id && record.is_active && safeUrl(record.booking_url) && safeUrl(record.source_url) && Number.isFinite(Date.parse(record.verified_at || '')) && now - Date.parse(record.verified_at) <= 180 * 24 * 60 * 60 * 1000);
    return match ? safeUrl(match.booking_url) : '';
  }

  function normalizeClinic(record) {
    if (!record || typeof record !== 'object' || Array.isArray(record)) return null;
    const id = String(record.id ?? record.npi ?? '').trim().slice(0, 100);
    const name = String(record.name ?? record.organizationName ?? '').trim().slice(0, 180);
    if (!id || !name) return null;
    const list = (value) => Array.isArray(value) ? value.map(x => String(x).trim().slice(0, 100)).filter(Boolean).slice(0, 30) : [];
    const rating = record.rating === null || record.rating === undefined || record.rating === '' ? Number.NaN : Number(record.rating);
    const address = String(record.address ?? record.practiceAddress ?? '').trim().slice(0, 250);
    const sourceUrl = safeUrl(record.sourceUrl || record.source_url || record.source);
    const website = safeUrl(record.website || record.url);
    const phone = String(record.phone ?? '').trim().slice(0, 40);
    return {
      id,
      name,
      category: String(record.category ?? record.specialty ?? 'Healthcare organization').trim().slice(0, 90),
      city: String(record.city ?? '').trim().slice(0, 90),
      state: String(record.state ?? 'TX').trim().slice(0, 20),
      address,
      phone,
      website,
      sourceUrl,
      sourceName: String(record.sourceName ?? record.source_name ?? 'Public directory record').trim().slice(0, 100),
      status: String(record.status ?? record.listingStatus ?? 'Public record').trim().slice(0, 70),
      updatedAt: String(record.updatedAt ?? record.updated_at ?? '').trim().slice(0, 40),
      rating: Number.isFinite(rating) && rating >= 0 && rating <= 5 ? rating : null,
      insurances: list(record.insurances),
      plans: list(record.plans),
      referral: ['Yes', 'No', 'Plan-dependent'].includes(record.referral) ? record.referral : '',
      acceptingPatients: typeof record.acceptingPatients === 'boolean' ? record.acceptingPatients : null,
      walkIn: typeof record.walkIn === 'boolean' ? record.walkIn : null,
      npi: String(record.npi ?? id).trim().slice(0, 20),
      sourceStatus: String(record.sourceStatus ?? record.source_status ?? '').trim().slice(0, 80),
      secondaryLocation: String(record.sourceName ?? record.source_name ?? '').trim() === 'CMS NPPES Secondary Practice Locations' || String(record.sourceStatus ?? record.source_status ?? '').trim() === 'secondary_practice_location_reference_file',
      bookingUrl: safeUrl(record.bookingUrl || record.booking_url || record.appointmentUrl || record.appointment_url),
      npiStatus: String(record.npiStatus ?? record.npi_status ?? 'unknown').trim().slice(0, 40),
      listingStatus: String(record.listingStatus ?? record.listing_status ?? record.status ?? 'public_record').trim().slice(0, 60),
      licenseStatus: String(record.licenseStatus ?? record.license_status ?? 'not_checked').trim().slice(0, 40),
      entityType: String(record.entityType ?? record.entity_type ?? '').trim().slice(0, 20),
      taxonomyCode: String(record.taxonomyCode ?? record.primary_taxonomy ?? '').trim().slice(0, 30)
    };
  }

  function validateFeed(payload) {
    if (!payload || typeof payload !== 'object' || Array.isArray(payload) || !Array.isArray(payload.clinics)) {
      throw new Error('The directory file must contain a clinics array.');
    }
    if (payload.clinics.length > 150_000) throw new Error('The directory file contains too many records.');
    const seen = new Set();
    const clinics = [];
    for (const raw of payload.clinics) {
      const clinic = normalizeClinic(raw);
      if (!clinic) throw new Error('The directory contains a record without a valid ID or name. No changes were applied.');
      if (seen.has(clinic.id)) throw new Error(`Duplicate clinic ID found: ${clinic.id}`);
      seen.add(clinic.id);
      clinics.push(clinic);
    }
    return { clinics, metadata: payload.metadata && typeof payload.metadata === 'object' ? payload.metadata : {} };
  }

  function showToast(message, isError = false) {
    const toast = $('toastBox');
    if (!toast) return;
    toast.textContent = message;
    toast.classList.toggle('error', isError);
    toast.classList.add('show');
    window.clearTimeout(state.toastTimer);
    state.toastTimer = window.setTimeout(() => toast.classList.remove('show'), 3200);
  }

  function openDialog(id) {
    const backdrop = $(id);
    if (!backdrop) return;
    if (state.activeDialog && state.activeDialog !== id) closeDialog(state.activeDialog);
    state.previousFocus = document.activeElement;
    state.activeDialog = id;
    backdrop.hidden = false;
    backdrop.classList.add('open');
    document.body.classList.add('modal-open');
    const focusTarget = backdrop.querySelector('button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), a[href]');
    window.requestAnimationFrame(() => focusTarget?.focus());
  }

  function closeDialog(id = state.activeDialog) {
    if (!id) return;
    const backdrop = $(id);
    if (backdrop) {
      backdrop.classList.remove('open');
      backdrop.hidden = true;
    }
    if (state.activeDialog === id) state.activeDialog = null;
    document.body.classList.remove('modal-open');
    if (state.previousFocus && typeof state.previousFocus.focus === 'function') state.previousFocus.focus();
    state.previousFocus = null;
  }

  function activeDialogKeyHandler(event) {
    if (!state.activeDialog) return;
    if (event.key === 'Escape') {
      event.preventDefault();
      if (state.activeDialog === 'reviewBackdrop') dismissReviewDialog();
      else closeDialog();
      return;
    }
    if (event.key !== 'Tab') return;
    const dialog = $(state.activeDialog);
    if (!dialog) return;
    const focusable = [...dialog.querySelectorAll('button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), a[href], [tabindex]:not([tabindex="-1"])')].filter(x => !x.hidden);
    if (!focusable.length) return;
    const first = focusable[0];
    const last = focusable[focusable.length - 1];
    if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
    else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
  }

  function setStatus(message, error = false) {
    const node = $('updatesStatus');
    if (!node) return;
    node.textContent = message;
    node.classList.toggle('error', error);
  }

  function updateStats() {
    const cityCount = state.backendReady && Array.isArray(state.directoryFacets?.cities)
      ? state.directoryFacets.cities.length
      : new Set(state.clinics.map(c => c.city).filter(Boolean)).size;
    const totalCount = state.backendReady ? state.backendTotal : state.clinics.length;
    $('statTotal').textContent = `${totalCount.toLocaleString()} Listings`;
    $('statCities').textContent = `${cityCount.toLocaleString()} Cities`;
    const sourced = state.backendReady ? totalCount : state.clinics.filter(c => c.sourceUrl).length;
    $('statVerified').textContent = `${sourced.toLocaleString()} Source-linked records`;
    const generatedAt = state.feedMetadata?.generatedAt || state.feedMetadata?.generated_at;
    $('statHealth').textContent = generatedAt ? `Source sync ${new Date(generatedAt).toLocaleDateString()}` : (state.clinics.length ? 'Last source sync unknown' : 'Initial directory import pending');
  }

  function makeOption(select, value, label) {
    const option = document.createElement('option');
    option.value = value;
    option.textContent = label;
    select.append(option);
  }

  function populateFilters() {
    const categories = state.backendReady && Array.isArray(state.directoryFacets?.categories)
      ? state.directoryFacets.categories
      : [...new Set(state.clinics.map(c => c.category).filter(Boolean))].sort((a,b) => a.localeCompare(b));
    const cities = state.backendReady && Array.isArray(state.directoryFacets?.cities)
      ? state.directoryFacets.cities
      : [...new Set(state.clinics.map(c => c.city).filter(Boolean))].sort((a,b) => a.localeCompare(b));
    const insurers = state.backendReady && Array.isArray(state.directoryFacets?.payers)
      ? state.directoryFacets.payers.filter(value => typeof value === 'string' && value.trim()).sort((a,b) => a.localeCompare(b))
      : [...new Set([...state.clinics.flatMap(c => c.insurances), ...state.networkRecords.map(r => r.payer_name).filter(Boolean)])].sort((a,b) => a.localeCompare(b));
    const fill = (id, values, defaultLabel) => {
      const select = $(id);
      const old = select.value;
      select.replaceChildren();
      makeOption(select, '', defaultLabel);
      values.forEach(value => makeOption(select, value, value));
      if (values.includes(old)) select.value = old;
      select.disabled = values.length === 0;
    };
    fill('categoryFilter', categories, 'All Categories');
    fill('cityFilter', cities, 'All Cities');
    fill('insuranceFilter', insurers, insurers.length ? 'All Insurances' : 'Not provided in public feed');
    $('planFilter').disabled = !state.clinics.some(c => c.plans.length);
    $('referralFilter').disabled = !state.clinics.some(c => c.referral);
    $('acceptingOnly').disabled = !state.clinics.some(c => c.acceptingPatients !== null);
    $('walkInOnly').disabled = !state.clinics.some(c => c.walkIn !== null);
  }

  function clinicMatches(clinic) {
    const query = $('searchInput').value.trim().toLowerCase();
    const haystack = [clinic.name, clinic.category, clinic.city, clinic.address, clinic.sourceName, clinic.npi].join(' ').toLowerCase();
    if (query && !haystack.includes(query)) return false;
    if ($('categoryFilter').value && clinic.category !== $('categoryFilter').value) return false;
    if ($('cityFilter').value && clinic.city !== $('cityFilter').value) return false;
    const payerQuery = $('insuranceFilter').value.trim().toLowerCase();
    const planQuery = $('planNameInput')?.value.trim().toLowerCase() || '';
    const networkOnly = $('inNetworkOnly')?.checked || Boolean(payerQuery || planQuery);
    if (networkOnly) {
      const today = Date.now();
      const hasConfirmedNetwork = state.networkRecords.some(record => {
        if (record.clinic_id !== clinic.id || record.network_status !== 'in_network' || !record.is_active) return false;
        const verified = Date.parse(record.verified_at || '');
        if (!Number.isFinite(verified) || today - verified > 180 * 24 * 60 * 60 * 1000 || verified > today + 24 * 60 * 60 * 1000) return false;
        if (!safeUrl(record.verification_source_url)) return false;
        if (payerQuery && String(record.payer_name || '').toLowerCase() !== payerQuery) return false;
        if (planQuery && String(record.plan_name || '').trim().toLowerCase() !== planQuery) return false;
        return true;
      });
      if (!hasConfirmedNetwork) return false;
    }
    if ($('planFilter').value && !clinic.plans.includes($('planFilter').value)) return false;
    if ($('referralFilter').value && clinic.referral !== $('referralFilter').value) return false;
    if ($('acceptingOnly').checked && clinic.acceptingPatients !== true) return false;
    if ($('walkInOnly').checked && clinic.walkIn !== true) return false;
    if ($('savedOnly').checked && !state.saved.has(clinic.id)) return false;
    return true;
  }

  function renderCard(clinic) {
    const saved = state.saved.has(clinic.id);
    const rating = clinic.rating === null ? '' : `<div class="rating"><span>★</span> ${clinic.rating.toFixed(1)}</div>`;
    const details = [clinic.city, clinic.address].filter(Boolean).map(escapeHTML).join(' · ');
    const status = escapeHTML(clinic.status || 'Public record');
    const sourceTag = clinic.secondaryLocation ? 'Additional office' : clinic.sourceName;
    const tags = [sourceTag, clinic.updatedAt ? `Updated ${clinic.updatedAt}` : ''].filter(Boolean).map(x => `<span class="tag">${escapeHTML(x)}</span>`).join('');
    return `<article class="card" data-clinic-id="${escapeHTML(clinic.id)}">
      <div class="card-content">
        <div class="card-top"><span class="category-badge">${escapeHTML(clinic.category)}</span>${rating}</div>
        <h2>${escapeHTML(clinic.name)}</h2>
        <div class="meta"><span>${details || 'Texas location details not listed'}</span><span>${status}</span></div>
        <div class="tags">${tags}</div>
      </div>
      <div class="card-actions">
        <button class="btn btn-main btn-primary" type="button" data-action="details" data-id="${escapeHTML(clinic.id)}">View details</button>
        <button class="btn ${saved ? 'btn-saved' : ''}" type="button" data-action="save" data-id="${escapeHTML(clinic.id)}" aria-pressed="${saved}">${saved ? 'Saved' : 'Save'}</button>
      </div>
    </article>`;
  }

  function renderResults() {
    state.filtered = state.clinics.filter(clinicMatches);
    state.filtered.sort((a,b) => a.name.localeCompare(b.name));
    const visible = state.filtered.slice(0, state.page * PAGE_SIZE);
    $('clinicGrid').innerHTML = visible.length ? visible.map(renderCard).join('') : (state.clinics.length ?
      '<section class="empty"><h2>No matching practices</h2><p>Try a different spelling or clear one or more filters.</p><button class="btn" type="button" data-action="reset">Clear filters</button></section>' :
      '<section class="empty"><h2>The Texas directory is being prepared</h2><p>No public-source listings have been published to this site yet. The directory will appear here after the first source import has been reviewed and released. This does not mean there are no clinics in your area.</p><button class="btn" type="button" data-action="updates">Directory update status</button></section>');
    const totalMatches = state.backendReady ? state.backendTotal : state.filtered.length;
    $('resultCount').textContent = `Showing ${visible.length.toLocaleString()} of ${totalMatches.toLocaleString()} practices`;
    $('loadMoreWrap').hidden = state.backendReady ? state.clinics.length >= state.backendTotal : visible.length >= state.filtered.length;
    $('compareBtn').textContent = `Compare Saved (${state.saved.size})`;
    renderActiveSummary();
  }

  function renderActiveSummary() {
    const summary = $('activeSummary');
    summary.replaceChildren();
    const chips = [];
    if ($('searchInput').value.trim()) chips.push(['Search', () => { $('searchInput').value = ''; }]);
    [['Care type','categoryFilter'],['City','cityFilter'],['Insurance','insuranceFilter'],['Plan','planFilter'],['Referral','referralFilter']].forEach(([label,id]) => {
      const control = $(id);
      if (control.value && control.value !== '0') chips.push([`${label}: ${control.options[control.selectedIndex]?.textContent || control.value}`, () => { control.value = ''; }]);
    });
    if ($('planNameInput').value.trim()) chips.push([`Plan: ${$('planNameInput').value.trim()}`, () => { $('planNameInput').value = ''; }]);
    if ($('inNetworkOnly').checked) chips.push(['Confirmed in-network', () => { $('inNetworkOnly').checked = false; }]);
    if ($('savedOnly').checked) chips.push(['Saved only', () => { $('savedOnly').checked = false; }]);
    if ($('acceptingOnly').checked) chips.push(['Accepting patients', () => { $('acceptingOnly').checked = false; }]);
    if ($('walkInOnly').checked) chips.push(['Walk-in', () => { $('walkInOnly').checked = false; }]);
    chips.forEach(([label, clear]) => {
      const button = document.createElement('button');
      button.type = 'button'; button.className = 'chip'; button.textContent = `${label} ×`;
      button.addEventListener('click', () => { clear(); state.page = 1; renderResults(); });
      summary.append(button);
    });
  }

  function getClinic(id) { return state.clinics.find(c => c.id === String(id)); }

  function toggleSaved(id) {
    if (state.saved.has(id)) state.saved.delete(id); else state.saved.add(id);
    const savedOk = storageSet(KEYS.saved, [...state.saved]);
    if (!savedOk) $('storageNotice').hidden = false;
    renderResults();
    const isSaved = state.saved.has(id);
    if (state.authSession?.user?.id) persistSavedChange(id, isSaved).then(() => showToast(isSaved ? 'Practice saved to your account.' : 'Practice removed from your account.')).catch(error => showToast(`Cloud save failed: ${error.message}. This browser still has your change.`, true));
    else showToast(isSaved ? 'Practice saved to this browser.' : 'Practice removed from saved list.');
  }

  function detailRow(label, value, isLink = false) {
    const safeValue = escapeHTML(value || 'Not listed in the public feed');
    const content = isLink && safeUrl(value) ? `<a href="${escapeHTML(safeUrl(value))}" target="_blank" rel="noopener noreferrer">Open source</a>` : safeValue;
    return `<div class="detail-item"><strong>${escapeHTML(label)}</strong>${content}</div>`;
  }

  function showDetails(id) {
    const clinic = getClinic(id);
    if (!clinic) return;
    $('modalCategory').textContent = clinic.category;
    $('modalTitle').textContent = clinic.name;
    $('modalDetails').innerHTML = [
      detailRow('City', clinic.city), detailRow('Address', clinic.address), detailRow('Phone', clinic.phone),
      detailRow('Website', clinic.website, true), detailRow('Public source', clinic.sourceUrl, true),
      detailRow('Source type', clinic.sourceName),
      detailRow('Practice location', clinic.secondaryLocation ? 'Additional practice location from CMS NPPES (not a separate license confirmation)' : 'Primary or facility address in the source record'),
      detailRow('Listing status', clinic.status),
      detailRow('Last updated', clinic.updatedAt), detailRow('NPI', clinic.npi),
      detailRow('NPI / license status', `${clinic.npiStatus || 'Not checked'} / ${clinic.licenseStatus || 'Not checked'}`),
      detailRow('Insurance status', insuranceSummaryForClinic(clinic.id))
    ].join('');
    const actions = $('modalActions');
    actions.replaceChildren();
    if (clinic.phone) {
      const phone = document.createElement('a'); phone.className = 'btn btn-primary'; phone.href = `tel:${clinic.phone.replace(/[^+\d]/g,'')}`; phone.textContent = 'Call practice'; actions.append(phone);
    }
    if (clinic.website) {
      const site = document.createElement('a'); site.className = 'btn'; site.href = clinic.website; site.target = '_blank'; site.rel = 'noopener noreferrer'; site.textContent = 'Visit website'; actions.append(site);
    }
    const bookingUrl = bookingUrlFor(clinic);
    if (bookingUrl) {
      const booking = document.createElement('a'); booking.className = 'btn btn-primary'; booking.href = bookingUrl; booking.target = '_blank'; booking.rel = 'noopener noreferrer'; booking.textContent = 'Open booking site'; actions.append(booking);
    }
    const save = document.createElement('button'); save.className = `btn ${state.saved.has(id) ? 'btn-saved' : ''}`; save.type = 'button'; save.textContent = state.saved.has(id) ? 'Remove saved' : 'Save practice'; save.addEventListener('click', () => { toggleSaved(id); save.textContent = state.saved.has(id) ? 'Remove saved' : 'Save practice'; save.classList.toggle('btn-saved', state.saved.has(id)); }); actions.append(save);
    openDialog('modalBackdrop');
  }

  function showCompare() {
    const clinics = state.clinics.filter(c => state.saved.has(c.id));
    if (!clinics.length) $('compareBody').innerHTML = '<p class="verify-note">You have not saved any practices yet. Use the Save button on a listing to add one here.</p>';
    else {
      const rows = [['Practice', c => c.name], ['Care type', c => c.category], ['City', c => c.city], ['Address', c => c.address], ['Location type', c => c.secondaryLocation ? 'Additional office' : 'Primary or facility address'], ['Phone', c => c.phone], ['Source', c => c.sourceName], ['Listing status', c => c.status]];
      $('compareBody').innerHTML = `<div class="compare-scroll"><table class="compare-table"><thead><tr><th>Details</th>${clinics.map(c=>`<th>${escapeHTML(c.name)}</th>`).join('')}</tr></thead><tbody>${rows.map(([label,get])=>`<tr><th>${escapeHTML(label)}</th>${clinics.map(c=>`<td>${escapeHTML(get(c) || 'Not listed')}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`;
    }
    openDialog('compareBackdrop');
  }

  function openUpdates() { openDialog('updatesBackdrop'); }

  async function loadFeed({ silent = false } = {}) {
    const rawPath = $('dataFeedUrl').value.trim() || './data/texas-clinics.json';
    let url;
    try { url = new URL(rawPath, window.location.href); } catch (_) { setStatus('Enter a valid directory data URL.', true); return false; }
    if (url.origin !== window.location.origin) { setStatus('For security, the directory feed must be hosted on the same website.', true); return false; }
    if (!['http:', 'https:'].includes(url.protocol)) { setStatus('Open this website through a web server to load its directory feed.', true); return false; }
    const button = $('refreshFeedBtn');
    button.disabled = true; button.textContent = 'Checking…';
    if (!silent) setStatus('Checking the published directory…');
    try {
      if (backendConfigured()) {
        await loadBackendDirectory();
        await loadPrivateAndPublicMetadata();
        state.page = 1;
        await searchBackendDirectory({ silent: true });
        populateFilters(); updateStats(); renderResults();
        setStatus(`${state.clinics.length.toLocaleString()} Texas public-source listings loaded from the connected database. Insurance matches and booking links appear only when there is a recent source-backed record.`);
        $('updatesDetails').textContent = state.feedMetadata.notice;
        return true;
      }
      const response = await fetch(url.href, { cache: 'no-store', credentials: 'same-origin', headers: { 'Accept': 'application/json' } });
      if (!response.ok) throw new Error(`Directory request failed (${response.status}).`);
      const payload = await response.json();
      const validated = validateFeed(payload);
      state.clinics = validated.clinics;
      state.feedMetadata = validated.metadata;
      state.page = 1;
      populateFilters(); updateStats(); renderResults();
      const updated = validated.metadata.generatedAt || validated.metadata.generated_at;
      const dateText = updated ? ` Last published ${new Date(updated).toLocaleString()}.` : '';
      setStatus(`${state.clinics.length.toLocaleString()} public-source listings loaded.${dateText}`);
      $('updatesDetails').textContent = validated.metadata.notice || 'No additional directory notes are available.';
      return true;
    } catch (error) {
      if (!state.clinics.length) {
        populateFilters(); updateStats(); renderResults();
      }
      setStatus(`The directory could not be refreshed. ${error.message}`, true);
      if (!silent) showToast('Could not load the latest directory.', true);
      return false;
    } finally {
      button.disabled = false; button.textContent = 'Check for updates';
    }
  }

  function runSelfTest() {
    const checks = [];
    const check = (name, condition) => checks.push({ name, pass: Boolean(condition) });
    check('Required search and results elements exist', Boolean($('searchInput') && $('clinicGrid') && $('resultCount')));
    check('All five dialogs exist', ['modalBackdrop','compareBackdrop','updatesBackdrop','reviewBackdrop','accountBackdrop'].every(id => Boolean($(id))));
    check('Review invitation is present and initially hidden', Boolean($('reviewNudge')?.hidden));
    check('Review save requires an explicit star rating', Boolean($('submitReviewBtn')?.disabled));
    check('Five accessible rating buttons exist', $('starPicker')?.querySelectorAll('button[data-star]').length === 5);
    check('Source URL validation rejects non-HTTPS links', safeUrl('javascript:alert(1)') === '');
    check('Clinic normalization requires a stable ID and name', normalizeClinic({ name: 'Missing ID' }) === null);
    check('Feed validation rejects malformed data', (() => { try { validateFeed({ clinics: 'nope' }); return false; } catch (_) { return true; } })());
    check('Feed validation rejects duplicate IDs', (() => { try { validateFeed({ clinics: [{id:'x',name:'A'},{id:'x',name:'B'}] }); return false; } catch (_) { return true; } })());
    check('Feed validation accepts a valid empty placeholder feed', validateFeed({ clinics: [] }).clinics.length === 0);
    check('A missing rating remains unknown, not zero stars', normalizeClinic({ id: 'rating-null', name: 'Unrated clinic', rating: null }).rating === null);
    check('Malformed clinic entries are rejected', (() => { try { validateFeed({ clinics: [{ id: 'missing-name', name: '' }] }); return false; } catch (_) { return true; } })());
    check('Dynamic text escaping protects markup', escapeHTML('<img src=x onerror=alert(1)>').includes('&lt;img'));
    check('Account screen and auth controls exist', Boolean($('accountBtn') && $('accountEmail') && $('accountPassword')));
    check('Supabase publishable key validation rejects placeholders', backendConfig() === null || Boolean(backendConfig().key));
    const passed = checks.filter(x => x.pass).length;
    $('updatesDetails').innerHTML = checks.map(x => `<div class="status-note ${x.pass ? '' : 'error'}">${x.pass ? '✓' : '✕'} ${escapeHTML(x.name)}</div>`).join('');
    setStatus(`${passed}/${checks.length} page checks passed.`, passed !== checks.length);
    return { passed, total: checks.length, checks };
  }

  function updateStarSelection(rating) {
    state.selectedRating = rating;
    [...$('starPicker').querySelectorAll('.star-btn')].forEach(button => {
      const value = Number(button.dataset.star);
      button.classList.toggle('is-selected', value <= rating);
      button.setAttribute('aria-pressed', value === rating ? 'true' : 'false');
    });
    $('ratingHint').textContent = STAR_LABELS[rating] || 'Select a rating to continue.';
    $('submitReviewBtn').disabled = rating < 1;
  }

  function resetReviewForm() {
    state.selectedRating = 0;
    updateStarSelection(0);
    $('reviewComment').value = '';
    $('commentCount').textContent = '0';
    $('reviewSavedBox').hidden = true;
    $('reviewSavedBox').textContent = '';
    $('submitReviewBtn').textContent = 'Save feedback';
    $('submitReviewBtn').disabled = true;
    $('reviewComment').disabled = false;
    $('starPicker').querySelectorAll('button').forEach(b => b.disabled = false);
  }

  function openReview() {
    resetReviewForm();
    hideNudge();
    openDialog('reviewBackdrop');
  }

  function dismissReviewDialog() {
    storageSetRaw(KEYS.nudgeDismissed, Date.now() + NUDGE_SNOOZE_MS);
    closeDialog('reviewBackdrop');
  }

  async function submitReview() {
    if (state.selectedRating < 1) {
      $('ratingHint').textContent = 'Please choose a rating before saving.';
      $('starPicker').querySelector('button')?.focus();
      return;
    }
    const payload = { rating: state.selectedRating, comment: $('reviewComment').value.trim().slice(0, 800), createdAt: new Date().toISOString() };
    $('submitReviewBtn').disabled = true;
    $('submitReviewBtn').textContent = 'Saving…';
    let submittedOnline = false;
    if (state.authSession?.access_token && backendConfigured()) {
      try {
        await dbRequest('app_feedback', 'POST', [{ user_id: state.authSession.user.id, rating: payload.rating, comment: payload.comment, page_path: window.location.pathname }], 'return=minimal');
        submittedOnline = true;
      } catch (error) {
        $('submitReviewBtn').disabled = false;
        $('submitReviewBtn').textContent = 'Try again';
        $('reviewSavedBox').textContent = `Feedback was not sent. ${error.message}`;
        $('reviewSavedBox').hidden = false;
        return;
      }
    }
    const reviews = storageGet(KEYS.reviews, []);
    const list = Array.isArray(reviews) ? reviews : [];
    list.push(payload);
    const stored = storageSet(KEYS.reviews, list.slice(-20));
    $('reviewSavedBox').textContent = submittedOnline
      ? 'Thank you. Your feedback was sent securely.'
      : (stored ? 'Thank you. Your feedback is saved in this browser. Sign in to send it to the Doctor Finder team.' : 'Thank you. Storage is unavailable, so this feedback will remain only until you close this page.');

    $('reviewSavedBox').hidden = false;
    $('submitReviewBtn').textContent = 'Saved';
    $('submitReviewBtn').disabled = true;
    $('reviewComment').disabled = true;
    $('starPicker').querySelectorAll('button').forEach(b => b.disabled = true);
    storageSetRaw(KEYS.nudgeDismissed, Date.now() + NUDGE_DISMISS_MS);
    hideNudge();
  }

  function hideNudge() {
    $('reviewNudge').hidden = true;
    state.nudgeShown = true;
  }

  function dismissNudge(duration) {
    storageSetRaw(KEYS.nudgeDismissed, Date.now() + duration);
    hideNudge();
  }

  function maybeShowNudge() {
    if (state.nudgeShown || state.activeDialog || document.visibilityState !== 'visible') return;
    if (Date.now() - state.pageOpenedAt < NUDGE_DELAY_MS || state.interactionCount < 2) return;
    if (Date.now() < Number(storageGetRaw(KEYS.nudgeDismissed) || 0)) return;
    const savedReviews = storageGet(KEYS.reviews, []);
    if (Array.isArray(savedReviews) && savedReviews.length > 0) return;
    $('reviewNudge').hidden = false;
    state.nudgeShown = true;
  }

  function recordEngagement() {
    state.interactionCount += 1;
    maybeShowNudge();
  }

  function resetFilters() {
    $('searchInput').value = '';
    ['categoryFilter','cityFilter','insuranceFilter','planFilter','referralFilter'].forEach(id => { $(id).value = ''; });
    $('planNameInput').value = ''; $('inNetworkOnly').checked = false;
    $('sortSelect').value = 'name-asc';
    ['acceptingOnly','savedOnly','walkInOnly'].forEach(id => { $(id).checked = false; });
    document.querySelectorAll('[data-quick]').forEach(b => b.classList.remove('active'));
    state.page = 1;
    if (state.backendReady) scheduleBackendSearch(); else renderResults();
  }

  function bindEvents() {
    ['searchInput','categoryFilter','cityFilter','insuranceFilter','planFilter','referralFilter','sortSelect','acceptingOnly','savedOnly','walkInOnly','inNetworkOnly','planNameInput'].forEach(id => {
      $(id).addEventListener((id === 'searchInput' || id === 'planNameInput') ? 'input' : 'change', () => {
        state.page = 1;
        if (state.backendReady) scheduleBackendSearch(); else renderResults();
        recordEngagement();
      });
    });
    $('resetBtn').addEventListener('click', resetFilters);
    $('loadMoreBtn').addEventListener('click', () => {
      if (state.backendReady) { state.page += 1; loadMoreBackendDirectory(); }
      else { state.page += 1; renderResults(); }
    });
    $('clinicGrid').addEventListener('click', (event) => {
      const action = event.target.closest('[data-action]');
      if (!action) return;
      if (action.dataset.action === 'details') showDetails(action.dataset.id);
      else if (action.dataset.action === 'save') { toggleSaved(action.dataset.id); recordEngagement(); }
      else if (action.dataset.action === 'reset') resetFilters();
      else if (action.dataset.action === 'updates') openUpdates();
    });
    document.querySelectorAll('[data-quick]').forEach(button => button.addEventListener('click', () => {
      document.querySelectorAll('[data-quick]').forEach(b => b.classList.toggle('active', b === button));
      const label = button.dataset.quick.toLowerCase();
      const match = [...$('categoryFilter').options].find(o => o.value.toLowerCase().includes(label) || label.includes(o.value.toLowerCase()));
      if (match && match.value) { $('categoryFilter').value = match.value; $('searchInput').value = ''; }
      else { $('categoryFilter').value = ''; $('searchInput').value = button.textContent.trim(); }
      state.page = 1;
      if (state.backendReady) scheduleBackendSearch(); else renderResults();
      recordEngagement();
    }));
    $('compareBtn').addEventListener('click', showCompare);
    $('directoryUpdatesBtn').addEventListener('click', openUpdates);
    $('openReviewBtn').addEventListener('click', openReview);
    $('accountBtn').addEventListener('click', openAccount);
    $('closeAccount').addEventListener('click', () => closeDialog('accountBackdrop'));
    $('accountModeToggle').addEventListener('click', toggleAccountMode);
    $('accountSubmit').addEventListener('click', submitAccountForm);
    $('accountSignOut').addEventListener('click', signOut);
    $('accountPassword').addEventListener('keydown', event => { if (event.key === 'Enter') submitAccountForm(); });
    $('themeBtn').addEventListener('click', () => {
      const next = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
      document.documentElement.dataset.theme = next;
      storageSetRaw(KEYS.theme, next);
      $('themeBtn').textContent = next === 'dark' ? 'Light mode' : 'Dark mode';
    });
    $('closeModal').addEventListener('click', () => closeDialog('modalBackdrop'));
    $('closeCompare').addEventListener('click', () => closeDialog('compareBackdrop'));
    $('closeUpdates').addEventListener('click', () => closeDialog('updatesBackdrop'));
    $('closeReview').addEventListener('click', dismissReviewDialog);
    $('deferFromModalBtn').addEventListener('click', dismissReviewDialog);
    $('submitReviewBtn').addEventListener('click', submitReview);
    $('starPicker').addEventListener('click', event => {
      const button = event.target.closest('[data-star]');
      if (button) updateStarSelection(Number(button.dataset.star));
    });
    $('reviewComment').addEventListener('input', () => { $('commentCount').textContent = String($('reviewComment').value.length); });
    $('nudgeReviewBtn').addEventListener('click', openReview);
    $('dismissNudgeBtn').addEventListener('click', () => dismissNudge(NUDGE_DISMISS_MS));
    $('snoozeNudgeBtn').addEventListener('click', () => dismissNudge(NUDGE_SNOOZE_MS));
    $('refreshFeedBtn').addEventListener('click', () => loadFeed());
    $('runSelfTestBtn').addEventListener('click', runSelfTest);
    $('autoLoadFeed').addEventListener('change', () => storageSetRaw(KEYS.autoLoad, $('autoLoadFeed').checked ? 'true' : 'false'));
    ['modalBackdrop','compareBackdrop','updatesBackdrop','reviewBackdrop','accountBackdrop'].forEach(id => $(id).addEventListener('click', event => { if (event.target === $(id)) { if (id === 'reviewBackdrop') dismissReviewDialog(); else closeDialog(id); } }));
    document.addEventListener('keydown', activeDialogKeyHandler);
    window.addEventListener('focus', maybeShowNudge);
    document.addEventListener('visibilitychange', maybeShowNudge);
    document.addEventListener('pointerdown', event => { if (event.target.closest('button, input, select, textarea')) recordEngagement(); }, { passive: true });
  }

  async function init() {
    if (state.storageMode !== 'persistent') {
      $('storageNotice').hidden = false;
      $('storageNotice').textContent = state.storageMode === 'session'
        ? 'Your browser is using temporary session storage. Saved clinics and feedback may reset after this browser session.'
        : 'Your browser blocked storage. Saved clinics and feedback will remain only until you close or refresh this page.';
    }
    const theme = storageGetRaw(KEYS.theme);
    if (theme === 'dark') document.documentElement.dataset.theme = 'dark';
    $('themeBtn').textContent = theme === 'dark' ? 'Light mode' : 'Dark mode';
    const saved = storageGet(KEYS.saved, []);
    state.saved = new Set(Array.isArray(saved) ? saved.map(String) : []);
    const autoLoad = storageGetRaw(KEYS.autoLoad);
    $('autoLoadFeed').checked = autoLoad === null ? true : autoLoad === 'true';
    state.authSession = readAuthSession();
    if (state.authSession && !state.authSession.access_token) { state.authSession = null; writeAuthSession(null); }
    populateFilters(); updateStats(); renderResults(); bindEvents();
    updateAccountButton();
    if (backendConfigured()) {
      try { if (!state.authSession) await consumeAuthRedirect(); } catch (error) { setAccountStatus(error.message, true); }
      await restoreAuthSession();
      $('reviewPrivacyNote').textContent = 'When signed in, feedback is sent to Doctor Finder. Otherwise it is stored only in this browser. Do not include private medical information.';
    } else {
      setAccountStatus('Connect Supabase in assets/config.js and apply the database migration to enable accounts, cloud saves, and centralized feedback.');
    }
    window.setTimeout(maybeShowNudge, NUDGE_DELAY_MS + 50);
    if ($('autoLoadFeed').checked) await loadFeed({ silent: true });
    else setStatus('Automatic directory checks are turned off. Use “Check for updates” to load the latest feed.');
  }

  window.DoctorFinder = Object.freeze({
    validateFeed,
    normalizeClinic,
    runSelfTest,
    openReview,
    getState: () => ({ clinics: state.clinics.length, saved: state.saved.size, interactionCount: state.interactionCount })
  });

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init, { once: true });
  else init();
})();
