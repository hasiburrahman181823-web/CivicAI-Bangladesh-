import React, {useEffect, useState} from 'react';
import {request} from '../api/client';

const intents = {
  track: /status|track|progress|update|অবস্থা|অগ্রগতি|ট্র্যাক|খবর|obostha|koto dur|amar ticket|আগের অভিযোগ/i,
  proof: /photo|video|evidence|proof|প্রমাণ|ছবি|ভিডিও|chobi|chhobi|proman/i,
  submit: /submit|file|complain|report|অভিযোগ|জমা|নিয়ম|নিয়ম|ovijog|obhijog|kivabe|কীভাবে/i,
  location: /location|address|map|ঠিকানা|লোকেশন|মানচিত্র|thikana/i,
};
const answers = {
  track:['Use your tracking ID and private key below.','নিচে ট্র্যাকিং আইডি ও ব্যক্তিগত চাবি দিয়ে অগ্রগতি দেখুন।'],
  proof:['You can attach a relevant photo (up to 2 MB) or a video (up to 12 MB and 30 seconds). Describe what the evidence shows.','সংশ্লিষ্ট ছবি (২ MB পর্যন্ত) অথবা ভিডিও (১২ MB ও ৩০ সেকেন্ড পর্যন্ত) যোগ করতে পারেন। তাতে কী দেখা যাচ্ছে লিখুন।'],
  submit:['Describe what happened and where. Select automatic category or choose one. Guests enter a Bangladesh mobile number. Save the tracking ID and private key after submitting.','কী ঘটেছে এবং কোথায় ঘটেছে লিখুন। ক্যাটাগরি স্বয়ংক্রিয় রাখতে বা বেছে নিতে পারেন। অতিথি হলে বাংলাদেশি মোবাইল নম্বর দিন। জমা দেওয়ার পর ট্র্যাকিং আইডি ও চাবি রাখুন।'],
  location:['Open the map pin beside the area field. Search for a place or show your current location, then choose “Use this location”.','এলাকার ঘরের পাশে ম্যাপ পিন খুলুন। জায়গা খুঁজে বা বর্তমান অবস্থান দেখে “এই অবস্থান ব্যবহার করুন” চাপুন।'],
  other:['I can help with submitting a complaint, evidence, location or tracking. Which would you like?','অভিযোগ জমা, প্রমাণ, লোকেশন বা টিকিটের অগ্রগতি নিয়ে জানতে পারেন। কোনটিতে সাহায্য লাগবে?'],
};

export function CivicAssistant({language, TrackingForm, t}) {
  const bn=language==='bn', [question,setQuestion]=useState(''), [history,setHistory]=useState([]);
  const last=history.at(-1)?.intent;
  function ask(e) {
    e.preventDefault();
    const value=question.trim();
    if (!value) return;
    const intent=Object.keys(intents).find(key=>intents[key].test(value)) ||
      (/how|কীভাবে|কিভাবে|kamne/i.test(value) && last==='track' ? 'track' : 'other');
    setHistory(h=>[...h.slice(-5),{value,intent}]); setQuestion('');
  }
  return <details className="citizen-card citizen-container" style={{marginBlock:'1rem',padding:'1rem'}}>
    <summary>{bn?'নাগরিক সহকারী':'Civic assistant'}</summary>
    <div aria-live="polite">{history.map(({value,intent},i)=><div key={i}><strong>{value}</strong><p>{answers[intent][bn?1:0]}</p></div>)}</div>
    {last==='track' && <TrackingForm t={t}/>}
    <form className="citizen-form" onSubmit={ask}><label>{bn?'কী জানতে চান?':'What would you like to know?'}
      <input value={question} maxLength={240} onChange={e=>setQuestion(e.target.value)} placeholder={bn?'যেমন, আমার অভিযোগের অবস্থা কী?':'e.g. How do I track my complaint?'}/></label>
      <button className="citizen-button" disabled={!question.trim()}>{bn?'জিজ্ঞেস করুন':'Ask'}</button></form>
  </details>;
}

export function IntelligenceDashboard({language}) {
  const bn=language==='bn', [data,setData]=useState(null), [failed,setFailed]=useState(false), [department,setDepartment]=useState('');
  useEffect(()=>{
    const c=new AbortController();
    const refresh=()=>request('/admin/civic-intelligence',{signal:c.signal})
      .then(v=>{setData(v);setFailed(false);}).catch(()=>{if(!c.signal.aborted)setFailed(true);});
    refresh();const timer=setInterval(refresh,15000);return ()=>{c.abort();clearInterval(timer);};
  },[]);
  return <section className="panel civic-operations"><h2>{bn?'বিভাগীয় অভিযোগ ও জরুরি সতর্কতা':'Department queues and emergency alerts'}</h2>
    {failed && <p role="alert">{bn?'তথ্য আনতে সমস্যা হয়েছে।':'Could not refresh this report.'}</p>}
    {data && <>
      <div role="status"><strong>{bn?'খোলা জরুরি সতর্কতা':'Open emergency alerts'} · {data.alerts.length}</strong>
        {data.alerts.map(a=><p key={a.id}>{a.area} — {a.summary}</p>)}</div>
      <label>{bn?'বিভাগ':'Department'} <select value={department} onChange={e=>setDepartment(e.target.value)}>
        <option value="">{bn?'সব বিভাগ':'All departments'}</option>{Object.keys(data.departments).map(k=><option key={k}>{k}</option>)}</select></label>
      <div className="operations-table"><table><thead><tr>{(bn?['বিভাগ · ২৮ দিন','অভিযোগ','সমাধান','প্রথম উত্তর (মধ্যক ঘণ্টা)','লেখার অনুভূতি']:['Department · 28 days','Reports','Resolved','Median first response (h)','Text sentiment']).map(k=><th key={k}>{k}</th>)}</tr></thead>
        <tbody>{Object.entries(data.departments).filter(([k])=>!department||department===k).map(([k,v])=><tr key={k}><th>{k}</th><td>{v.count}</td><td>{v.resolved}</td><td>{v.response_hours??'—'}</td><td>{Object.entries(v.sentiment).map(([s,n])=>s+' '+n).join(', ')}</td></tr>)}</tbody></table></div>
      {data.queue?.filter(q=>!department||q.department===department).slice(0,25).map(q=><p key={q.id}><strong>{q.department}</strong> · {q.priority} · {q.summary} <small>{q.id}</small></p>)}
      <h3>{bn?'এলাকাভিত্তিক প্রবণতা':'Area trends'}</h3>
      <p>{bn?'আগামী সাত দিনের অনুমান গত চার সপ্তাহের মূল টিকিটের ওজনযুক্ত গড়।':'Next week’s estimate uses a weighted average of original tickets over four weeks.'}</p>
      {data.hotspots.length===0?<p>{bn?'একই এলাকায় অন্তত তিনটি মূল টিকিট প্রয়োজন।':'At least three original tickets in one area are needed.'}</p>:<table><thead><tr>{(bn?['এলাকা','আগের সপ্তাহ','গত সপ্তাহ','আগামী সপ্তাহ (অনুমান)']:['Area','Prior week','Last week','Next week (estimate)']).map(x=><th key={x}>{x}</th>)}</tr></thead><tbody>{data.hotspots.map(h=><tr key={h.area}><th>{h.area}</th><td>{h.previous_7_days}</td><td>{h.last_7_days}</td><td>{h.next_7_days}</td></tr>)}</tbody></table>}
    </>}
  </section>;
}

export function CaseIntelligence({item,language}) {
  const a=item.analysis?.assessment, bn=language==='bn';
  const [note,setNote]=useState(a?.llm_review?.note||''),[busy,setBusy]=useState(false);
  if(!a)return null;
  async function review(){
    setBusy(true);
    try {const value=await request('/admin/civic-intelligence/'+item.id+'/review',{method:'POST'});setNote(value.note);}
    catch(e){setNote(e.status===503?(bn?'LLM সেবা এই মুহূর্তে পাওয়া যাচ্ছে না।':'LLM review is unavailable.'):(bn?'আবার চেষ্টা করুন।':'Please try again.'));}
    finally{setBusy(false);}
  }
  return <section><h3>{bn?'অভিযোগের সারাংশ':'Complaint summary'}</h3><p>{a.summary}</p>
    <p>{a.department?.[bn?'bn':'en']} · {a.urgency}</p>
    {item.duplicate_of&&<p>{bn?'মূল টিকিট':'Parent ticket'} · {item.duplicate_of}</p>}
    {a.evidence&&<p>{bn?'ছবির বিষয় ও দৃশ্যমান ক্ষতি':'Evidence match and visible extent'} · {a.evidence.category_match} · {a.evidence.severity}. {a.evidence.previously_seen?(bn?'একই ফাইল আগেও এসেছে।':'The same evidence was seen before.'):''} {bn?'ছবির উৎস মানব যাচাইসাপেক্ষ।':'Image provenance requires verification.'}</p>}
    <button type="button" className="secondary" disabled={busy} onClick={review}>{bn?'বিস্তারিত AI পর্যালোচনা':'Request deeper AI review'}</button>
    {note&&<p role="status">{note}</p>}
  </section>;
}
