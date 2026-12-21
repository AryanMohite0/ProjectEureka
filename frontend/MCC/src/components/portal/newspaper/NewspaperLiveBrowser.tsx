'use client';

import React from 'react';
import { MaterialIcon } from '@/components/shared/MaterialIcon';
import { Skeleton } from '@/components/shared/Skeleton';
import { useDashboardStore } from '@/stores/dashboardStore';
import { formatDisplayDate } from '@/lib/newspaper/selection';
import type { NewspaperUiError } from '@/lib/newspaper/selection';
import { useNewspaperSelection } from '@/lib/newspaper/useNewspaperSelection';
import { NewspaperPageNavigation } from './NewspaperPageNavigation';
import { NewspaperSelectionBar } from './NewspaperSelectionBar';

interface ErrorPanelProps {
  error: NewspaperUiError;
  language: 'en' | 'mr';
  onRetry?: () => void;
}

const ErrorPanel: React.FC<ErrorPanelProps> = ({ error, language, onRetry }) => {
  const isAuth = error.kind === 'unauthenticated' || error.kind === 'forbidden';
  const colorClass = isAuth
    ? 'bg-amber-50 border-amber-300 text-amber-900'
    : 'bg-red-50 border-red-200 text-red-900';

  return (
    <div
      role="alert"
      className={`rounded-xl border p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3 ${colorClass}`}
    >
      <div className="space-y-0.5">
        <div className="text-xs font-bold uppercase tracking-wider flex items-center gap-1.5">
          <MaterialIcon name="warning" size="xs" />
          <span>{error.errorCode}</span>
          {error.status > 0 && <span className="font-mono opacity-80">HTTP {error.status}</span>}
        </div>
        <p className="text-xs">{error.message}</p>
      </div>
      {error.canRetry && onRetry && (
        <button
          type="button"
          onClick={onRetry}
          className="h-8 px-3 bg-white hover:bg-slate-100 border border-slate-300 text-slate-900 rounded-lg text-xs font-semibold shrink-0 cursor-pointer"
        >
          {language === 'mr' ? 'पुन्हा प्रयत्न करा' : 'Retry'}
        </button>
      )}
    </div>
  );
};

export const NewspaperLiveBrowser: React.FC = () => {
  const { language } = useDashboardStore();
  const {
    state,
    regionalEditions,
    availableDates,
    selectedPublication,
    selectedEditionSummary,
    handoff,
    selectPublication,
    selectEditionCode,
    selectPublishDate,
    selectPage,
    retryPublications,
    retryEditions,
    retryEditionDetail,
  } = useNewspaperSelection(true);

  const handleRefresh = () => {
    if (!state.publicationsLoaded || state.publicationsError) {
      retryPublications();
      return;
    }
    retryEditions();
    if (state.activeEditionId) {
      retryEditionDetail();
    }
  };

  const hasEditionMatch = Boolean(selectedEditionSummary && state.activeEditionId);

  return (
    <div className="p-4 sm:p-5 max-w-[1780px] w-full mx-auto space-y-4">
      <NewspaperSelectionBar
        language={language}
        publications={state.publications}
        publicationsLoading={state.publicationsLoading}
        selectedPublicationCode={state.selectedPublicationCode}
        onSelectPublication={selectPublication}
        regionalEditions={regionalEditions}
        editionsLoading={state.editionsLoading}
        editionsTruncated={state.editionsTruncated}
        selectedEditionCode={state.selectedEditionCode}
        onSelectEditionCode={selectEditionCode}
        availableDates={availableDates}
        selectedPublishDate={state.selectedPublishDate}
        dateLookupLoading={state.dateLookupLoading}
        onSelectPublishDate={selectPublishDate}
        onRefresh={handleRefresh}
        refreshDisabled={state.publicationsLoading || state.editionsLoading || state.detailLoading}
      />

      {/* Publication error */}
      {state.publicationsError && (
        <ErrorPanel error={state.publicationsError} language={language} onRetry={retryPublications} />
      )}

      {/* No publications */}
      {!state.publicationsLoading &&
        !state.publicationsError &&
        state.publicationsLoaded &&
        state.publications.length === 0 && (
          <div className="bg-white rounded-xl border border-slate-200 p-8 text-center space-y-1.5">
            <MaterialIcon name="newspaper" size="md" className="text-slate-400 mx-auto" />
            <h2 className="text-sm font-bold text-slate-900">
              {language === 'mr' ? 'कोणतेही वृत्तपत्र उपलब्ध नाही' : 'No Publications Available'}
            </h2>
            <p className="text-xs text-slate-500">
              {language === 'mr'
                ? 'सध्या अधिकृत खात्यासाठी कोणतेही सक्रिय वृत्तपत्र नोंदवलेले नाही.'
                : 'No active newspaper publications were returned by the backend.'}
            </p>
          </div>
        )}

      {/* Editions error */}
      {state.editionsError && (
        <ErrorPanel error={state.editionsError} language={language} onRetry={retryEditions} />
      )}

      {/* Date lookup error */}
      {state.dateLookupError && (
        <ErrorPanel error={state.dateLookupError} language={language} onRetry={retryEditions} />
      )}

      {/* No matching edition for selected publication / region / date */}
      {selectedPublication &&
        !state.publicationsError &&
        !state.editionsLoading &&
        !state.editionsError &&
        !state.dateLookupLoading &&
        state.editionsLoaded &&
        !hasEditionMatch && (
          <div className="bg-white rounded-xl border border-slate-200 p-8 text-center space-y-1.5">
            <MaterialIcon name="calendar_today" size="md" className="text-slate-400 mx-auto" />
            <h2 className="text-sm font-bold text-slate-900">
              {language === 'mr' ? 'निवडलेल्या दिनांकासाठी आवृत्ती उपलब्ध नाही' : 'No Matching Edition Found'}
            </h2>
            <p className="text-xs text-slate-500">
              {state.selectedPublishDate
                ? language === 'mr'
                  ? `${selectedPublication.display_name} (${state.selectedEditionCode ?? 'सर्व'}) — ${formatDisplayDate(state.selectedPublishDate, language)} (${state.selectedPublishDate})`
                  : `No authorized issue found for ${selectedPublication.display_name}${state.selectedEditionCode ? ` / ${state.selectedEditionCode}` : ''} on ${formatDisplayDate(state.selectedPublishDate, language)} (${state.selectedPublishDate}).${state.editionsTruncated ? ' Initial discovery loaded only the most recent 500 editions; try selecting another region or date.' : ''}`
                : language === 'mr'
                  ? `${selectedPublication.display_name} साठी सध्या कोणतीही अधिकृत आवृत्ती उपलब्ध नाही.`
                  : `No authorized editions are currently available for ${selectedPublication.display_name}.${state.editionsTruncated ? ' Discovery was truncated at 500 recent editions.' : ''}`}
            </p>
          </div>
        )}

      {/* Detail error */}
      {state.detailError && (
        <ErrorPanel error={state.detailError} language={language} onRetry={retryEditionDetail} />
      )}

      {/* Page inventory loading skeleton */}
      {state.detailLoading && (
        <div className="space-y-3" aria-busy="true">
          <div className="bg-white rounded-xl border border-slate-200 p-3 flex items-center gap-2">
            {Array.from({ length: 8 }).map((_, i) => (
              <Skeleton key={i} className="h-8 w-10 rounded-lg" />
            ))}
          </div>
          <div className="bg-white rounded-xl border border-slate-200 p-6 space-y-3">
            <Skeleton className="h-5 w-64" />
            <Skeleton className="h-4 w-96" />
            <Skeleton className="h-24 w-full" />
          </div>
        </div>
      )}

      {/* Dynamic physical page navigation */}
      {!state.detailLoading && !state.detailError && state.editionDetail && state.pages.length > 0 && (
        <NewspaperPageNavigation
          language={language}
          pages={state.pages}
          selectedPageId={state.selectedPageId}
          expectedPageCount={state.editionDetail.edition.expected_page_count}
          editionStatus={state.processingStatus?.edition_status ?? state.editionDetail.edition.status}
          onSelectPage={selectPage}
        />
      )}

      {/* Empty page inventory for a valid edition */}
      {!state.detailLoading &&
        !state.detailError &&
        state.editionDetail &&
        state.pages.length === 0 && (
          <div className="bg-white rounded-xl border border-slate-200 p-8 text-center space-y-1.5">
            <MaterialIcon name="description" size="md" className="text-slate-400 mx-auto" />
            <h2 className="text-sm font-bold text-slate-900">
              {language === 'mr' ? 'या आवृत्तीसाठी पृष्ठे अद्याप उपलब्ध नाहीत' : 'No Pages Available Yet'}
            </h2>
            <p className="text-xs text-slate-500">
              {language === 'mr'
                ? `आवृत्ती स्थिती: ${state.editionDetail.edition.status}`
                : `Edition status: ${state.editionDetail.edition.status}. Pages will appear once registered.`}
            </p>
          </div>
        )}

      {/* Clean Phase 5C handoff metadata panel (no mock broadsheet, image, OCR, search, or clipping) */}
      {!state.detailLoading && !state.detailError && handoff && (
        <section
          aria-label={language === 'mr' ? 'निवडलेल्या पृष्ठाचा तपशील' : 'Selected page metadata'}
          className="bg-white rounded-xl border border-slate-200 p-5 shadow-2xs space-y-4"
        >
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-3">
            <div>
              <h2 className="text-base font-bold text-slate-900">
                {handoff.publicationName} — {handoff.regionalEditionCode} —{' '}
                {formatDisplayDate(handoff.publishDate, language)}
              </h2>
              <p className="text-xs text-slate-500 font-mono mt-0.5">
                Physical Page #{handoff.physicalPageNumber}
                {handoff.printedPageNumber ? ` • Printed: ${handoff.printedPageNumber}` : ''}
                {handoff.supplementLabel ? ` • Supplement: ${handoff.supplementLabel}` : ''}
                {handoff.isDoublePageSpread === true ? ' • Double-page spread' : ''}
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-2 text-[11px] font-mono">
              <span className="px-2 py-0.5 rounded bg-slate-100 text-slate-800 border border-slate-200">
                Edition: {handoff.editionStatus}
              </span>
              <span className="px-2 py-0.5 rounded bg-slate-100 text-slate-800 border border-slate-200">
                Page: {handoff.pageStatus}
              </span>
              {handoff.imagesReadyPages !== null && (
                <span className="px-2 py-0.5 rounded bg-blue-50 text-blue-800 border border-blue-200">
                  Images Ready: {handoff.imagesReadyPages}
                </span>
              )}
            </div>
          </div>

          <dl className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3 text-xs">
            <div className="p-3 rounded-lg bg-slate-50 border border-slate-200">
              <dt className="text-[10px] font-bold uppercase tracking-wider text-slate-500">
                Edition ID
              </dt>
              <dd className="font-mono text-[11px] text-slate-800 break-all mt-1">{handoff.editionId}</dd>
            </div>
            <div className="p-3 rounded-lg bg-slate-50 border border-slate-200">
              <dt className="text-[10px] font-bold uppercase tracking-wider text-slate-500">
                Selected Page ID
              </dt>
              <dd className="font-mono text-[11px] text-slate-800 break-all mt-1">
                {handoff.selectedPageId}
              </dd>
            </div>
            <div className="p-3 rounded-lg bg-slate-50 border border-slate-200">
              <dt className="text-[10px] font-bold uppercase tracking-wider text-slate-500">
                Image &amp; OCR Availability
              </dt>
              <dd className="text-slate-800 font-semibold mt-1">
                Image: {handoff.imageAvailable ? 'Available' : 'Unavailable'} • Text:{' '}
                {handoff.ocrTextAvailable ? 'Available' : 'Unavailable'}
              </dd>
            </div>
            <div className="p-3 rounded-lg bg-slate-50 border border-slate-200">
              <dt className="text-[10px] font-bold uppercase tracking-wider text-slate-500">
                Image Dimensions / SHA-256
              </dt>
              <dd className="font-mono text-[11px] text-slate-800 break-all mt-1">
                {handoff.imageWidthPx !== null && handoff.imageHeightPx !== null
                  ? `${handoff.imageWidthPx}×${handoff.imageHeightPx} px (${handoff.imageOrientation ?? '—'})`
                  : handoff.imageAvailable
                    ? 'On image load (5C headers)'
                    : 'Unavailable'}{' '}
                • {handoff.imageSha256 ? `${handoff.imageSha256.slice(0, 12)}…` : '—'} • Verified:{' '}
                {handoff.accuracyVerified ? 'true' : 'false'}
              </dd>
            </div>
          </dl>

          <div className="rounded-lg border border-dashed border-slate-300 bg-slate-50 p-4 text-xs text-slate-600 flex items-center gap-2.5">
            <MaterialIcon name="info" size="xs" className="text-slate-500 shrink-0" />
            <span>
              {language === 'mr'
                ? 'पृष्ठ प्रतिमा दर्शक, ओसीआर मजकूर आणि शोध सुविधा फेज ५क मध्ये जोडली जाईल. कात्रण (Clipping) फेज ५ड मध्ये जोडले जाईल. येथे कोणतीही काल्पनिक (Mock) बातमी दाखवलेली नाही.'
                : 'Static page image viewer, OCR text panel, and Marathi search integration are scheduled for Phase 5C; manual clipping is scheduled for Phase 5D. No mock newspaper content is displayed in live mode.'}
            </span>
          </div>
        </section>
      )}
    </div>
  );
};
