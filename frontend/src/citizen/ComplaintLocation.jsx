import React, {useRef, useState} from 'react';
import {LocateFixed, MapPin, Search, X} from 'lucide-react';
import {BangladeshBasemap, bangladeshView, isMapped} from '../components/ReportMap';
import {translateWorkspace} from '../workspaceLanguage';
import {request} from '../api/client';

function lookupLocation(mode, data, language, signal) {
  return request('/location/' + mode, {method: 'POST', body: JSON.stringify({...data, language}), signal});
}

const googleEmbedKey = import.meta.env.VITE_GOOGLE_MAPS_EMBED_KEY?.trim();

function googleMap(point) {
  const q = point ? `${point.latitude},${point.longitude}` : 'Bangladesh';
  if (googleEmbedKey) {
    const params = point ? {q, zoom: '17'} : {center: '23.8,90.2', zoom: '6'};
    return `https://www.google.com/maps/embed/v1/${point ? 'place' : 'view'}?${new URLSearchParams({key: googleEmbedKey, ...params})}`;
  }
  return `https://www.google.com/maps?${new URLSearchParams({q, z: point ? '17' : '6', output: 'embed'})}`;
}

const words = {
  bn: {
    open: 'ঢাকা জেলার মানচিত্র খুলুন', title: 'ঢাকা জেলার মানচিত্র', close: 'বন্ধ করুন',
    search: 'এলাকা, রাস্তা বা স্থাপনা খুঁজুন', placeholder: 'যেমন মিরপুর ১০, ঢাকা',
    show: 'এখানে Google Maps দেখুন', use: 'এই অবস্থান ব্যবহার করুন', current: 'বর্তমান অবস্থান দেখুন',
    results: 'মিল পাওয়া ঠিকানা', help: 'জায়গার নাম লিখে ম্যাপে দেখুন অথবা বর্তমান অবস্থান বেছে নিন। ঠিকানা দেখে প্রয়োজন হলে ফর্মে সংশোধন করুন।',
    waiting: 'বর্তমান অবস্থান খোঁজা হচ্ছে…', searching: 'ঠিকানা খোঁজা হচ্ছে…', resolving: 'পিনের ঠিকানা খোঁজা হচ্ছে…',
    denied: 'লোকেশন ব্যবহারের অনুমতি দিন অথবা জায়গার নাম লিখে খুঁজুন।', unavailable: 'বর্তমান অবস্থান পাওয়া যায়নি। লোকেশন চালু করে আবার চেষ্টা করুন।',
    empty: 'বাংলাদেশে এই নামে জায়গা পাওয়া যায়নি। জেলা বা এলাকার নাম যোগ করে খুঁজুন।',
    failed: 'ঠিকানা খোঁজার সেবা সাড়া দেয়নি। আবার চেষ্টা করুন।', short: 'জায়গার নাম অন্তত দুই অক্ষরে লিখুন।',
    noAddress: 'এই পিনের ঠিকানা পাওয়া যায়নি। কাছের রাস্তা বা স্থাপনার নাম লিখে খুঁজুন।',
    outside: 'শুধু ঢাকা জেলার অবস্থান গ্রহণ করা হয়।', selected: 'অভিযোগে অবস্থান যোগ হয়েছে।', clear: 'পিন সরান',
  },
  en: {
    open: 'Open Dhaka map', title: 'Dhaka district map', close: 'Close',
    search: 'Search an area, road or landmark', placeholder: 'e.g. Mirpur 10, Dhaka',
    show: 'Show Google Maps here', use: 'Use this location', current: 'Show my current location',
    results: 'Matching addresses', help: 'Search for a place or show your current location. Check the mapped address and edit it in the form if needed.',
    waiting: 'Finding your current location…', searching: 'Searching for addresses…', resolving: 'Looking up the address for this pin…',
    denied: 'Allow location access or search for the place by name.', unavailable: 'Location unavailable. Turn on device location and try again.',
    empty: 'No place found in Dhaka district. Try adding an area or landmark.', failed: 'Address lookup is unavailable. Please try again.',
    short: 'Enter at least two characters to search.', noAddress: 'No mapped address for this pin. Search for a nearby road or landmark.',
    outside: 'Only locations within Dhaka district are accepted.', selected: 'Location added to your complaint.', clear: 'Remove pin',
  },
};

export function ComplaintLocation({language, t, area, onChange, location, onLocation, disabled}) {
  const dialog = useRef(null);
  const active = useRef(null);
  const [point, setPoint] = useState(null);
  const [showMap, setShowMap] = useState(false);
  const [query, setQuery] = useState('');
  const [results, setResults] = useState([]);
  const [status, setStatus] = useState('');
  const labels = words[language];

  function begin(message) {
    active.current?.abort();
    const controller = new AbortController();
    active.current = controller;
    setStatus(message);
    return controller.signal;
  }

  function open() {
    begin('');
    setPoint(location);
    setQuery(location ? '' : area);
    setResults([]);
    setShowMap(Boolean(location));
    dialog.current.showModal();
  }

  async function search() {
    const term = query.trim();
    const signal = begin('');
    setShowMap(true);
    if (!term) return;
    setPoint(null);
    setResults([]);
    if (term.length < 2) { setStatus('short'); return; }
    setStatus('searching');
    try {
      const matches = await lookupLocation('search', {query: term}, language, signal);
      if (signal.aborted) return;
      setResults(matches);
      setPoint(matches[0] ?? null);
      setStatus(matches.length ? '' : 'empty');
    } catch {
      if (!signal.aborted) setStatus('failed');
    }
  }

  function locate() {
    const signal = begin('waiting');
    setShowMap(true);
    setQuery('');
    setPoint(null);
    setResults([]);
    if (!navigator.geolocation) { setStatus('unavailable'); return; }
    navigator.geolocation.getCurrentPosition(({coords}) => {
      if (signal.aborted) return;
      const next = {latitude: coords.latitude, longitude: coords.longitude};
      if (!isMapped(next)) { setStatus('outside'); return; }
      setPoint(next);
      setStatus('');
    }, error => {
      if (!signal.aborted) setStatus(error.code === 1 ? 'denied' : 'unavailable');
    }, {enableHighAccuracy: true, timeout: 15000, maximumAge: 0});
  }

  async function useLocation() {
    if (!point) return;
    const signal = begin('resolving');
    try {
      const {latitude, longitude} = point;
      const address = point.address || (await lookupLocation('reverse', {latitude, longitude}, language, signal))[0]?.address;
      if (signal.aborted) return;
      if (!address) { setStatus('outside'); return; }
      onLocation({latitude, longitude, address}, address);
      dialog.current.close();
    } catch {
      if (!signal.aborted) setStatus('failed');
    }
  }

  return <div className="citizen-complaint-location">
    <label htmlFor="complaint-area">{t.area} <span className="citizen-field-qualifier">({t.homeReport.required})</span></label>
    <div className="citizen-location-control">
      <button type="button" className="citizen-location-trigger" aria-label={labels.open}
        aria-haspopup="dialog" onClick={open} disabled={disabled}><MapPin size={19} aria-hidden="true"/></button>
      <input id="complaint-area" name="area" value={area} onChange={onChange}
        placeholder={t.areaPlaceholder} maxLength={1000} disabled={disabled}/>
    </div>
    <small>{language === 'bn' ? 'শুধু ঢাকা জেলার অভিযোগ গ্রহণ করা হয়। মানচিত্র থেকে ঢাকা জেলার স্থান নির্বাচন করুন।' : 'Only Dhaka district complaints are accepted. Select a place on the Dhaka map.'}</small>
    {location && <div className="citizen-location-selected">
      <small role="status">{labels.selected}</small>
      <button type="button" className="citizen-text-button" onClick={() => onLocation(null)} disabled={disabled}>{labels.clear}</button>
    </div>}
    <dialog className="citizen-card citizen-dialog citizen-map-dialog" ref={dialog} aria-labelledby="complaint-map-title"
      onClose={() => { active.current?.abort(); setShowMap(false); }}>
      <button type="button" className="citizen-close" aria-label={labels.close} onClick={() => dialog.current.close()}><X size={20}/></button>
      <h2 id="complaint-map-title">{labels.title}</h2>
      <p>{labels.help}</p>
      <label htmlFor="map-place-search">{labels.search}</label>
      <input id="map-place-search" type="search" value={query} maxLength={200} placeholder={labels.placeholder}
        onChange={e => { begin(''); setQuery(e.target.value); setPoint(null); setResults([]); }}
        onKeyDown={e => { if (e.key === 'Enter' && !e.nativeEvent.isComposing) { e.preventDefault(); search(); } }}/>
      {results.length > 1 && <label>{labels.results}
        <select value={results.indexOf(point)} onChange={e => setPoint(results[Number(e.target.value)])}>
          {results.map((r, i) => <option key={i} value={i}>{r.address}</option>)}
        </select>
      </label>}
      <div className="citizen-map-surface">
        {showMap ? <iframe className="citizen-google-map" title="Google Maps" src={googleMap(point)} referrerPolicy="strict-origin" allowFullScreen/>
          : <svg viewBox={bangladeshView} role="img" aria-label={labels.title}>
            <BangladeshBasemap translate={message => translateWorkspace(language, message)}/>
          </svg>}
        {!showMap && <small>Natural Earth</small>}
      </div>
      {point?.address && <p className="citizen-pin-address">{point.address}</p>}
      <div className="citizen-map-actions">
        <button type="button" className="citizen-button" onClick={search} disabled={status === 'searching'}><Search size={17}/>{labels.show}</button>
        <button type="button" className="citizen-button" onClick={useLocation} disabled={!point || status === 'resolving'}><MapPin size={17}/>{labels.use}</button>
        <button type="button" className="citizen-button" onClick={locate} disabled={status === 'waiting'}><LocateFixed size={17}/>{labels.current}</button>
      </div>
      <p role="status">{labels[status]}</p>
      <small>© <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noreferrer">OpenStreetMap contributors</a> · <a href="https://www.geonames.org/" target="_blank" rel="noreferrer">GeoNames</a></small>
    </dialog>
  </div>;
}
