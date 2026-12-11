import React, {useRef, useState} from 'react';
import {LocateFixed, MapPin, X} from 'lucide-react';
import {BangladeshBasemap, bangladeshView, isMapped, project} from '../components/ReportMap';
import {translateWorkspace} from '../workspaceLanguage';

const googleEmbedKey = import.meta.env.VITE_GOOGLE_MAPS_EMBED_KEY?.trim();

function googleMapUrls(point) {
  const query = point ? `${point.latitude},${point.longitude}` : 'Bangladesh';
  const search = new URLSearchParams({api: '1', query});
  const embed = point ? {q: query, zoom: '17'} : {center: '23.8,90.2', zoom: '6'};
  return {
    link: `https://www.google.com/maps/search/?${search}`,
    embed: googleEmbedKey
      ? `https://www.google.com/maps/embed/v1/${point ? 'place' : 'view'}?${new URLSearchParams({key: googleEmbedKey, ...embed})}`
      : `https://www.google.com/maps?${new URLSearchParams({q: query, z: point ? '17' : '6', output: 'embed'})}`,
  };
}

const words = {
  bn: {
    open: 'বাংলাদেশের মানচিত্র খুলুন', title: 'বাংলাদেশের মানচিত্র',
    help: 'বর্তমান অবস্থান দেখতে ডিভাইসের লোকেশন চালু করে ব্রাউজারকে অনুমতি দিন।',
    current: 'বর্তমান অবস্থান দেখুন', waiting: 'অবস্থান খোঁজা হচ্ছে…',
    denied: 'লোকেশন অনুমতি বন্ধ আছে। ডিভাইস ও ব্রাউজারের লোকেশন সেটিংস দেখে আবার চেষ্টা করুন।',
    unavailable: 'অবস্থান পাওয়া যায়নি। ডিভাইসের লোকেশন চালু করে আবার চেষ্টা করুন।',
    outside: 'বর্তমান অবস্থান বাংলাদেশের মানচিত্রের বাইরে।',
    found: 'মানচিত্রে আপনার বর্তমান অবস্থান দেখানো হয়েছে।',
    openGoogle: 'Google Maps-এ দেখুন', embedGoogle: 'এখানে Google Maps চালু করুন',
    googleHelp: 'Google Maps খুললে সেখানে মানচিত্রের পিন পাঠানো হবে।',
    accuracy: 'অবস্থানের আনুমানিক নির্ভুলতা',
    whole: 'পুরো বাংলাদেশ দেখুন', use: 'এই অবস্থান ব্যবহার করুন',
    selected: 'মানচিত্রের অবস্থান যোগ করা হয়েছে।', clear: 'পিন সরান', close: 'বন্ধ করুন',
  },
  en: {
    open: 'Open Bangladesh map', title: 'Bangladesh map',
    help: 'Turn on device location and allow browser access to see where you are.',
    current: 'Show my current location', waiting: 'Finding your location…',
    denied: 'Location permission is off. Check your device and browser settings, then try again.',
    unavailable: 'Could not find your location. Turn on device location and try again.',
    outside: 'Your current location is outside the Bangladesh map.',
    found: 'The map is centered on your current location.',
    openGoogle: 'Open in Google Maps', embedGoogle: 'Show Google Maps here',
    googleHelp: 'Opening Google Maps sends the map pin to Google.',
    accuracy: 'Approximate location accuracy',
    whole: 'Show all of Bangladesh', use: 'Use this location',
    selected: 'Map location added.', clear: 'Remove pin', close: 'Close',
  },
};

export function ComplaintLocation({language, t, area, onChange, location, onLocation, disabled}) {
  const dialog = useRef(null);
  const pending = useRef(false);
  const generation = useRef(0);
  const [point, setPoint] = useState(null);
  const [zoom, setZoom] = useState(false);
  const [showGoogle, setShowGoogle] = useState(false);
  const [status, setStatus] = useState('');
  const labels = words[language];
  const xy = point ? project(point.longitude, point.latitude) : null;
  const view = zoom && xy ? `${xy[0] - 55} ${xy[1] - 49} 110 98` : bangladeshView;
  const google = googleMapUrls(zoom ? point : null);
  const meters = new Intl.NumberFormat(language === 'bn' ? 'bn-BD' : 'en-GB', {
    style: 'unit', unit: 'meter', maximumFractionDigits: 0,
  });

  function locate() {
    if (pending.current) return;
    if (!navigator.geolocation) {
      setStatus('unavailable');
      return;
    }
    pending.current = true;
    const requestId = ++generation.current;
    setStatus('waiting');
    navigator.geolocation.getCurrentPosition(({coords}) => {
      if (requestId !== generation.current) return;
      pending.current = false;
      const next = {latitude: coords.latitude, longitude: coords.longitude, accuracy: coords.accuracy};
      if (!isMapped(next)) {
        setStatus('outside');
        return;
      }
      setPoint(next);
      setZoom(true);
      setStatus('found');
    }, error => {
      if (requestId !== generation.current) return;
      pending.current = false;
      setStatus(error.code === 1 ? 'denied' : 'unavailable');
    }, {enableHighAccuracy: true, timeout: 15000, maximumAge: 0});
  }

  function open(findCurrent) {
    setPoint(location);
    setZoom(Boolean(location));
    setStatus('');
    dialog.current.showModal();
    if (findCurrent) locate();
  }

  return <div className="citizen-complaint-location">
    <label htmlFor="complaint-area">{t.area}</label>
    <div className="citizen-location-control">
      <button type="button" className="citizen-location-trigger" aria-label={labels.open}
        aria-haspopup="dialog" onClick={() => open(false)} disabled={disabled}><MapPin size={19} aria-hidden="true"/></button>
      <input id="complaint-area" name="area" value={area} onChange={onChange}
        placeholder={t.areaPlaceholder} maxLength={120} disabled={disabled}/>
    </div>
    <button type="button" className="citizen-text-button citizen-current-location" aria-haspopup="dialog"
      onClick={() => open(true)} disabled={disabled}><LocateFixed size={17} aria-hidden="true"/>{labels.current}</button>
    {location && <div className="citizen-location-selected">
      <small role="status">{labels.selected}</small>
      <button type="button" className="citizen-text-button" onClick={() => onLocation(null)} disabled={disabled}>{labels.clear}</button>
    </div>}
    <dialog className="citizen-card citizen-dialog citizen-map-dialog" ref={dialog} aria-labelledby="complaint-map-title" onClose={() => {
      generation.current++;
      pending.current = false;
      setShowGoogle(false);
      setStatus('');
    }}>
      <button type="button" className="citizen-close" aria-label={labels.close} onClick={() => dialog.current.close()}><X size={20}/></button>
      <h2 id="complaint-map-title">{labels.title}</h2>
      <p>{labels.help}</p>
      <div className="citizen-map-surface">
        {showGoogle && google.embed ? <iframe className="citizen-google-map" src={google.embed}
          title="Google Maps" referrerPolicy="strict-origin" allowFullScreen/> : <>
          <svg viewBox={view} role="img" aria-label={labels.title}>
            <BangladeshBasemap translate={message => translateWorkspace(language, message)}/>
            {xy && <g transform={`translate(${xy.join(' ')})`} className="citizen-map-marker">
              <circle r={zoom ? 6 : 9} opacity=".25"/><circle r={zoom ? 2.3 : 4}/>
            </g>}
          </svg>
          <small>Natural Earth</small>
        </>}
      </div>
      <div className="citizen-map-actions">
        <button type="button" className="citizen-button" onClick={locate} disabled={status === 'waiting'}>
          <LocateFixed size={17} aria-hidden="true"/>{labels.current}
        </button>
        {zoom && <button type="button" className="citizen-text-button" onClick={() => setZoom(false)}>{labels.whole}</button>}
        <a className="citizen-text-button" href={google.link} target="_blank" rel="noopener noreferrer">{labels.openGoogle}</a>
        {google.embed && !showGoogle && <button type="button" className="citizen-text-button"
          onClick={() => setShowGoogle(true)}>{labels.embedGoogle}</button>}
      </div>
      {(zoom && point) && <small>{labels.googleHelp}</small>}
      <p role="status">{labels[status]}{zoom && Number.isFinite(point?.accuracy) &&
        ` ${labels.accuracy}: ±${meters.format(point.accuracy)}.`}</p>
      {point && <button type="button" className="citizen-button citizen-map-use" onClick={() => {
        onLocation({latitude: point.latitude, longitude: point.longitude});
        dialog.current.close();
      }}><MapPin size={17} aria-hidden="true"/>{labels.use}</button>}
    </dialog>
  </div>;
}
