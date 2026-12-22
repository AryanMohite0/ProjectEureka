'use client';

import { useEffect, useState, type FormEvent } from 'react';
import {
  getOperations, getProcessingStatus, retryFailedPage, uploadEdition,
  type NewspaperOperations as Access,
} from '@/lib/newspaper/client';
import { NEWSPAPER_MAX_UPLOAD_BYTES } from '@/lib/newspaper/config';
import {
  CANONICAL_PUBLICATION_CODES, NewspaperClientError,
  type CanonicalPublicationCode, type NewspaperEditionSummaryDTO,
  type NewspaperPageMetadataDTO, type NewspaperProcessingStatusDTO,
} from '@/lib/newspaper/types';

const titles: Record<CanonicalPublicationCode, string> = {
  lokmat: 'Lokmat', loksatta: 'Loksatta', maharashtratimes: 'Maharashtra Times',
  sakal: 'Sakal', lokmat_samachar: 'Lokmat Samachar',
};
const field = 'rounded border border-slate-300 bg-white px-2 py-1.5 text-slate-800';
const button = 'rounded bg-gov-primary px-3 py-2 font-semibold text-white disabled:opacity-50';

interface Props {
  edition: NewspaperEditionSummaryDTO | null;
  page: NewspaperPageMetadataDTO | null;
  reload: () => void;
  reloadPublications: () => void;
  mr: boolean;
}

export function NewspaperOperations({ edition, page, reload, reloadPublications, mr }: Props) {
  const [access, setAccess] = useState<Access | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState('');
  const [revision, setRevision] = useState(0);
  const [uploaded, setUploaded] = useState('');
  const [progress, setProgress] = useState<NewspaperProcessingStatusDTO | null>(null);
  const [offline, setOffline] = useState(false);
  const id = uploaded || edition?.edition_id;
  const manage = access?.can_manage === true;

  useEffect(() => {
    const controller = new AbortController();
    getOperations({ signal: controller.signal }).then(setAccess).catch(() => {
      if (!controller.signal.aborted) setAccess(null);
    });
    return () => controller.abort();
  }, [revision]);

  useEffect(() => {
    if (!manage || !id) return;
    const controller = new AbortController();
    const { signal } = controller;
    let timer: ReturnType<typeof setTimeout>;
    async function poll(target: string) {
      try {
        const next = await getProcessingStatus(target, { signal });
        if (signal.aborted) return;
        setOffline(false);
        setProgress(next);
        if (next.processing_pages + next.pending_or_queued_pages + next.retry_eligible_pages > 0) {
          timer = setTimeout(() => poll(target), 5000);
        }
      } catch {
        if (!signal.aborted) setOffline(true);
      }
    }
    void poll(id);
    return () => { clearTimeout(timer); controller.abort(); };
  }, [id, manage, revision]);

  if (!manage) return null;
  const current = progress?.edition_id === id ? progress : null;
  const receipt = (value?: string) => value ? new Date(value).toLocaleString(mr ? 'mr-IN' : 'en-IN') : '—';
  const retryable = page && page.edition_id === edition?.edition_id &&
    ['FAILED', 'RETRY_ELIGIBLE'].includes(page.status);

  async function mutate(run: () => Promise<string>) {
    if (busy) return;
    setBusy(true);
    setNotice('');
    try {
      setNotice(await run());
      setRevision(n => n + 1);
      reload();
    } catch (error) {
      setNotice(error instanceof NewspaperClientError ? error.message :
        (mr ? 'विनंती पूर्ण झाली नाही.' : 'Request failed. Check the edition before trying again.'));
    } finally {
      setBusy(false);
    }
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const data = new FormData(form);
    const file = data.get('file');
    if (!(file instanceof File) || !file.size || file.size > NEWSPAPER_MAX_UPLOAD_BYTES) {
      setNotice(mr ? '१०० MiB पर्यंतची फाइल निवडा.' : 'Choose a non-empty file up to 100 MiB.');
      return;
    }
    const code = data.get('publication') as CanonicalPublicationCode;
    void mutate(async () => {
      const { data: result } = await uploadEdition({
        publication_code: code, publication_name: titles[code], file, filename: file.name,
        edition_code: String(data.get('region')).trim().toLowerCase(),
        publish_date: String(data.get('date')),
      });
      setUploaded(result.edition_id);
      reloadPublications();
      form.reset();
      return result.deduplicated ? (mr ? 'अंक आधीच उपलब्ध आहे.' : 'Edition already registered.')
        : (mr ? 'अंक नोंदवला.' : 'Edition registered.');
    });
  }

  return (
    <details className="rounded-xl border border-slate-200 bg-white p-3 text-sm text-slate-800">
      <summary className="cursor-pointer font-semibold text-gov-primary">
        {mr ? 'अंक व्यवस्थापन' : 'Manage editions'} · {mr ? 'अपलोड व प्रक्रिया' : 'Upload and processing'}
      </summary>
      <div className="mt-3 flex flex-wrap gap-x-6 gap-y-1 text-xs text-slate-600">
        <span>{mr ? 'शेवटचे अपलोड' : 'Last upload'} · {receipt(access.last_upload)}</span>
        <span>SFTP · {access.sftp_enabled ? (mr ? 'सक्षम' : 'Enabled') : (mr ? 'बंद' : 'Disabled')}
          {' · '}{mr ? 'शेवटची प्राप्ती' : 'Last receipt'} {receipt(access.last_sftp_receipt)}</span>
      </div>
      <form onSubmit={submit} className="my-3 flex flex-wrap items-end gap-2 text-xs">
        <label className="grid gap-1">{mr ? 'वृत्तपत्र' : 'Publication'}
          <select name="publication" className={field} required>
            {CANONICAL_PUBLICATION_CODES.map(code => <option key={code} value={code}>{titles[code]}</option>)}
          </select>
        </label>
        <label className="grid gap-1">{mr ? 'आवृत्ती संकेत' : 'Regional edition code'}
          <input name="region" required maxLength={64} className={field} placeholder="mumbai-city" />
        </label>
        <label className="grid gap-1">{mr ? 'दिनांक' : 'Issue date'}
          <input name="date" type="date" required className={field} />
        </label>
        <label className="grid min-w-0 gap-1">PDF / ZIP · 100 MiB
          <input name="file" type="file" required accept=".pdf,.zip" className={field + ' w-full'} />
        </label>
        <button className={button} disabled={busy}>{mr ? 'अपलोड करा' : 'Upload edition'}</button>
      </form>
      <div className="flex flex-wrap items-center gap-3 border-t border-slate-100 pt-3 text-xs">
        {current && !offline && <span>
          {current.publication_code} · {current.edition_code} · {current.publish_date} · {current.edition_status}
          {' · '}{mr ? 'प्रतिमा' : 'Images'} {current.images_ready_pages}/{current.expected_page_count}
          {' · '}{mr ? 'पूर्ण' : 'Complete'} {current.completed_pages}
          {' · '}{mr ? 'अयशस्वी' : 'Failed'} {current.failed_pages}
        </span>}
        {offline && <span>{mr ? 'स्थिती उपलब्ध नाही' : 'Status unavailable'}</span>}
        {uploaded && <button className="underline" onClick={() => setUploaded('')}>
          {mr ? 'निवडलेला अंक' : 'Return to selected issue'}
        </button>}
        {!uploaded && edition && <span>{edition.source_type}</span>}
        {!uploaded && retryable && <button className={button} disabled={busy} onClick={() => mutate(async () => {
          await retryFailedPage(page.edition_id, page.page_id);
          return mr ? 'पृष्ठ पुन्हा रांगेत ठेवले.' : 'Page requeued.';
        })}>{mr ? 'पुन्हा प्रयत्न करा' : 'Retry page'} {page.physical_page_number}</button>}
        <button className="underline" disabled={busy} onClick={() => { setRevision(n => n + 1); reload(); reloadPublications(); }}>
          {mr ? 'स्थिती तपासा' : 'Refresh status'}
        </button>
      </div>
      <p role="status" className="text-xs font-medium">{busy ? (mr ? 'प्रक्रिया सुरू…' : 'Submitting…') : notice}</p>
    </details>
  );
}
