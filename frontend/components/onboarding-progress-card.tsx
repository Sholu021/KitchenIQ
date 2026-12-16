'use client';

import Link from 'next/link';
import { useQuery } from '@tanstack/react-query';
import { ArrowRight, ClipboardCheck, RefreshCw } from 'lucide-react';
import { getOnboardingStatus } from '@/lib/onboarding';

export default function OnboardingProgressCard() {
  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: ['onboarding-status'],
    queryFn: getOnboardingStatus,
    refetchOnWindowFocus: true,
    staleTime: 0,
  });

  const completed = data?.required_steps_completed ?? 0;
  const total = data?.required_steps_total ?? 2;
  const percentage = data?.progress_percentage ?? 0;

  return (
    <section
      aria-label="Onboarding setup progress"
      className="rounded-2xl border border-emerald-100 bg-white p-5 shadow-sm"
    >
      <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
        <div className="flex min-w-0 items-start gap-3">
          <div className="rounded-xl bg-emerald-50 p-2 text-emerald-700">
            <ClipboardCheck size={20} />
          </div>
          <div className="min-w-0">
            <h2 className="text-sm font-bold text-slate-900">Onboarding / Setup Checklist</h2>
            <p className="mt-1 text-xs text-slate-500">
              {isLoading
                ? 'Checking your restaurant setup…'
                : isError
                  ? 'Setup progress is temporarily unavailable.'
                  : data?.completed
                    ? 'Your required setup is complete.'
                    : 'Complete the required steps to set up your kitchen.'}
            </p>
          </div>
        </div>
        <div className="flex shrink-0 items-center gap-3">
          <div className="min-w-24">
            <div className="flex items-center justify-between text-xs font-semibold text-slate-600">
              <span>{isLoading ? 'Loading' : isError ? '—' : `${completed}/${total} required`}</span>
              <span>{isLoading || isError ? '—' : `${percentage}%`}</span>
            </div>
            <div className="mt-2 h-2 overflow-hidden rounded-full bg-slate-100">
              <div
                className="h-full rounded-full bg-emerald-500 transition-all"
                style={{ width: `${isLoading || isError ? 0 : percentage}%` }}
              />
            </div>
          </div>
          {isError && (
            <button
              type="button"
              onClick={() => void refetch()}
              aria-label="Retry loading setup progress"
              className="rounded-lg border border-slate-200 p-2 text-slate-500 hover:text-emerald-700"
            >
              <RefreshCw size={15} />
            </button>
          )}
          <Link
            href="/onboarding"
            className="inline-flex min-h-10 items-center gap-2 rounded-xl bg-emerald-600 px-4 py-2 text-xs font-bold text-white transition-colors hover:bg-emerald-700"
          >
            {data?.completed ? 'View checklist' : 'Continue setup'}
            <ArrowRight size={14} />
          </Link>
        </div>
      </div>
    </section>
  );
}
