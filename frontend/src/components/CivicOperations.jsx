import React, {useEffect, useState} from 'react';
import {request} from '../api/client';
import {useWorkspaceLanguage} from '../workspaceLanguage';
import './civicOperations.css';

export const reviewCategories = ['Electricity', 'Food', 'Gas', 'Health', 'Road', 'Safety', 'Fire', 'Waste', 'Water', 'Other'];
const priorities = ['Low', 'Medium', 'High', 'Critical'];

export function WardReport({language, admin = false, onOverdue}) {
  const [data, setData] = useState(null);
  const [failed, setFailed] = useState(false);
  const tr = (english, bangla) => language === 'bn' ? bangla : english;
  const number = new Intl.NumberFormat(language === 'bn' ? 'bn-BD' : 'en-GB');
  useEffect(() => {
    const controller = new AbortController();
    const refresh = () => request(admin ? '/admin/wards' : '/public/wards', {signal: controller.signal})
      .then(value => { setData(value); setFailed(false); })
      .catch(() => { if (!controller.signal.aborted) setFailed(true); });
    refresh();
    const timer = admin ? window.setInterval(refresh, 30000) : undefined;
    return () => { controller.abort(); window.clearInterval(timer); };
  }, [admin]);

  return <section className={admin ? 'panel civic-operations' : 'citizen-card civic-operations'}>
    <h2>{tr('Ward report', 'ওয়ার্ড রিপোর্ট')}</h2>
    <p>{tr('Complaints assigned to a ward, filed in the last 90 days.', 'গত ৯০ দিনে জমা দেওয়া ও ওয়ার্ডে বরাদ্দ পাওয়া অভিযোগ।')}</p>
    {admin && <button type="button" className="secondary" onClick={onOverdue}>{tr('Open overdue queue', 'মেয়াদ পেরোনো অভিযোগ দেখুন')}</button>}
    {failed && <p role="alert">{tr('The ward report could not be refreshed.', 'ওয়ার্ড রিপোর্ট হালনাগাদ করা যায়নি।')}</p>}
    {!data && !failed && <p role="status">{tr('Loading…', 'লোড হচ্ছে…')}</p>}
    {data && !data.wards.length && <p>{tr('No ward totals are available yet.', 'এখনো দেখানোর মতো ওয়ার্ডের তথ্য নেই।')}</p>}
    {data?.wards.length > 0 && <div className="operations-table" tabIndex={0}>
      <table>
        <thead><tr>{[
          tr('Ward', 'ওয়ার্ড'), tr('Submitted', 'জমা পড়েছে'), tr('Resolved', 'সমাধান হয়েছে'),
          tr('Overdue', 'মেয়াদ পেরিয়েছে'), tr('Median first response (hours)', 'প্রথম উত্তরের মধ্যক (ঘণ্টা)'),
        ].map(heading => <th key={heading} scope="col">{heading}</th>)}</tr></thead>
        <tbody>{data.wards.map(row => <tr key={row.ward}>
          <th scope="row">{row.ward}</th>
          <td>{number.format(row.submitted)}</td><td>{number.format(row.resolved)}</td>
          <td>{number.format(row.overdue)}</td>
          <td>{row.first_response_hours === null ? '–' : number.format(row.first_response_hours)}</td>
        </tr>)}</tbody>
      </table>
    </div>}
  </section>;
}

export function ReviewPilot({language}) {
  const {t} = useWorkspaceLanguage();
  const [progress, setProgress] = useState(null);
  const [current, setCurrent] = useState(null);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState(null);
  const tr = (english, bangla) => language === 'bn' ? bangla : english;
  const number = new Intl.NumberFormat(language === 'bn' ? 'bn-BD' : 'en-GB', {maximumFractionDigits: 1});
  useEffect(() => {
    const controller = new AbortController();
    request('/admin/pilot', {signal: controller.signal}).then(setProgress)
      .catch(error => { if (!controller.signal.aborted) setProblem(error); });
    return () => controller.abort();
  }, []);

  async function run(operation, form) {
    setBusy(true);
    setProblem(null);
    try {
      if (operation === 'start') {
        const result = await request('/admin/pilot/start', {method: 'POST'});
        setCurrent(result.case);
        setProgress(value => ({...value, completed: result.completed}));
      } else {
        const payload = {case_id: current.id, ...Object.fromEntries(form)};
        const result = await request('/admin/pilot/decision', {method: 'POST', body: JSON.stringify(payload)});
        setProgress(value => ({...value, completed: result.completed}));
        setCurrent(null);
      }
    } catch (error) {
      setProblem(error);
    } finally {
      setBusy(false);
    }
  }

  const results = progress?.results?.all;
  return <section className="panel civic-operations">
    <h2>{tr('Timed review study', 'সময় মেপে রিভিউ')}</h2>
    {problem && <p role="alert">{problem.status === 404
      ? tr('The pilot has not been configured on this server.', 'এই সার্ভারে পাইলট কনফিগার করা হয়নি।')
      : tr('The pilot could not complete this action. Please try again.', 'পাইলটে কাজটি সম্পন্ন হয়নি। আবার চেষ্টা করুন।')}</p>}
    {!progress && !problem && <p role="status">{tr('Loading…', 'লোড হচ্ছে…')}</p>}
    {progress?.reviewer && <>
      <p>{tr('Reviewer', 'রিভিউয়ার')} {progress.reviewer} · {number.format(progress.completed)}/{number.format(progress.total)}</p>
      {!current && progress.completed < progress.total && <button type="button" className="primary" disabled={busy} onClick={() => run('start')}>{tr('Start next timed case', 'পরের কেস শুরু করুন')}</button>}
      {progress.completed >= progress.total && <p role="status">{tr('All reviews saved.', 'সব রিভিউ জমা হয়েছে।')}</p>}
      {current && <form key={current.id} className="ticket-form" onSubmit={event => {
        event.preventDefault();
        run('decision', new FormData(event.currentTarget));
      }}>
        <p className="pilot-case">{current.text}</p>
        {current.suggestion && <p>{tr('AI suggestion', 'AI-এর প্রস্তাব')}: {t(current.suggestion.category)} / {t(current.suggestion.priority)}</p>}
        <label>{tr('Category', 'ক্যাটাগরি')}<select name="category" required defaultValue="">
          <option value="">{tr('Choose', 'বেছে নিন')}</option>{reviewCategories.map(value => <option key={value} value={value}>{t(value)}</option>)}
        </select></label>
        <label>{tr('Priority', 'অগ্রাধিকার')}<select name="priority" required defaultValue="">
          <option value="">{tr('Choose', 'বেছে নিন')}</option>{priorities.map(value => <option key={value} value={value}>{t(value)}</option>)}
        </select></label>
        <button className="primary" disabled={busy}>{tr('Save timed decision', 'সময় ও সিদ্ধান্ত জমা দিন')}</button>
      </form>}
    </>}
    {progress && !progress.reviewer && <>
      <p>A · {number.format(progress.completed.A)}/{number.format(progress.total)} · B · {number.format(progress.completed.B)}/{number.format(progress.total)}</p>
      {!results ? <p>{tr('Results become available after both reviews and independent reference labels.', 'দুজনের রিভিউ এবং স্বাধীন রেফারেন্স লেবেল পূর্ণ হলে ফল দেখা যাবে।')}</p>
        : <div className="operations-table" tabIndex={0}><table>
          <thead><tr>
            <th scope="col">{tr('Mode', 'পদ্ধতি')}</th><th scope="col">{tr('Median seconds', 'মধ্যক সেকেন্ড')}</th>
            <th scope="col">{tr('Correct category', 'সঠিক ক্যাটাগরি')}</th><th scope="col">{tr('Urgent cases missed', 'বাদ পড়া জরুরি কেস')}</th>
          </tr></thead>
          <tbody>{['manual', 'assisted'].map(mode => <tr key={mode}>
            <th scope="row">{mode === 'manual' ? tr('Manual', 'AI ছাড়া') : tr('AI-assisted', 'AI সহ')}</th>
            <td>{number.format(results[mode].median_seconds)}</td>
            <td>{number.format(results[mode].correct_category)}/{number.format(results[mode].cases)}</td>
            <td>{number.format(results[mode].urgent_missed)}/{number.format(results[mode].urgent_reference)}</td>
          </tr>)}</tbody>
        </table><p>{tr('Median paired seconds saved', 'জোড়াভিত্তিক মধ্যক সময় সাশ্রয়')}: {number.format(results.median_paired_seconds_saved)}</p></div>}
    </>}
  </section>;
}
