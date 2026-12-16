'use client';

import React, { useCallback, useEffect, useRef, useState } from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import {
  CheckCircle2,
  Circle,
  ArrowRight,
  ChefHat,
  Loader2,
  RefreshCw,
} from 'lucide-react';
import { useAuthStore } from '@/store/auth-store';
import { getOnboardingStatus } from '@/lib/onboarding';
import type { OnboardingStatus, OnboardingStepKey } from '@/lib/onboarding';

const steps: {
  key: OnboardingStepKey;
  title: string;
  description: string;
  href: string;
  required: boolean;
}[] = [
  {
    key: 'ingredients',
    title: 'Add your ingredients',
    description: 'Start with the ingredients your kitchen uses most often.',
    href: '/products',
    required: true,
  },
  {
    key: 'opening_stock',
    title: 'Set your opening stock',
    description: 'Record positive stock quantities to establish your inventory baseline.',
    href: '/inventory',
    required: true,
  },
  {
    key: 'recipes',
    title: 'Add your key recipes',
    description: 'Connect ingredients to menu items. This step is optional.',
    href: '/recipes',
    required: false,
  },
  {
    key: 'first_sale',
    title: 'Record your first sale',
    description: 'Sales data helps KitchenIQ build useful business insights.',
    href: '/sales',
    required: false,
  },
  {
    key: 'ai_insights',
    title: 'Explore AI Insights',
    description: 'See stock risks and operational recommendations. Optional.',
    href: '/ai-insights',
    required: false,
  },
];

export default function OnboardingPage() {
  const router = useRouter();
  const isAuthenticated = useAuthStore((state) => state.isAuthenticated);
  const isHydrated = useAuthStore((state) => state.isHydrated);
  const [status, setStatus] = useState<OnboardingStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const statusRequestRef = useRef<Promise<void> | null>(null);

  const refreshStatus = useCallback(() => {
    // Focus and visibility events can fire together. Reuse the in-flight
    // request so one browser interaction produces only one status fetch.
    if (statusRequestRef.current) return statusRequestRef.current;

    setLoading(true);
    setError('');
    const request = (async () => {
      try {
        const result = await getOnboardingStatus();
        setStatus(result);
      } catch {
        setError('We could not load your setup progress. Please try again.');
      } finally {
        statusRequestRef.current = null;
        setLoading(false);
      }
    })();
    statusRequestRef.current = request;
    return request;
  }, []);

  useEffect(() => {
    if (isHydrated && !isAuthenticated) router.replace('/login');
  }, [isAuthenticated, isHydrated, router]);

  useEffect(() => {
    if (isHydrated && isAuthenticated) void refreshStatus();
  }, [isHydrated, isAuthenticated, refreshStatus]);

  useEffect(() => {
    const handleFocus = () => {
      if (document.visibilityState === 'visible' && isAuthenticated) {
        void refreshStatus();
      }
    };
    window.addEventListener('focus', handleFocus);
    document.addEventListener('visibilitychange', handleFocus);
    return () => {
      window.removeEventListener('focus', handleFocus);
      document.removeEventListener('visibilitychange', handleFocus);
    };
  }, [isAuthenticated, refreshStatus]);

  if (!isHydrated || !isAuthenticated) return null;

  const requiredCompleted = status?.required_steps_completed ?? 0;
  const requiredTotal = status?.required_steps_total ?? 2;

  return (
    <main className="min-h-screen bg-slate-50 text-slate-900">
      <div className="mx-auto max-w-4xl px-4 py-8 sm:px-6 sm:py-12">
        <div className="flex items-center gap-3">
          <div className="rounded-xl bg-emerald-50 p-2 text-emerald-600">
            <ChefHat size={24} />
          </div>
          <div className="min-w-0">
            <p className="text-xs font-bold uppercase tracking-widest text-emerald-600">KitchenIQ Pro</p>
            <h1 className="text-2xl font-bold tracking-tight sm:text-3xl">Let’s set up your kitchen.</h1>
          </div>
        </div>

        <p className="mt-5 max-w-2xl text-sm leading-6 text-slate-600 sm:text-base">
          Complete the two required setup steps to establish your inventory. You can explore the optional steps now or return to them later.
        </p>

        <section
          aria-label="Required setup progress"
          className="mt-8 rounded-2xl border border-emerald-100 bg-emerald-50 p-4 sm:p-5"
        >
          <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
            <div>
              <p className="text-sm font-bold text-emerald-900">Your setup progress</p>
              <p className="mt-1 text-xs text-emerald-800">
                {loading
                  ? 'Checking your restaurant data…'
                  : `${requiredCompleted} of ${requiredTotal} required steps complete`}
              </p>
            </div>
            <span className="text-lg font-bold tabular-nums text-emerald-700">
              {loading ? '—' : `${status?.progress_percentage ?? 0}%`}
            </span>
          </div>
          <div className="mt-3 h-2 overflow-hidden rounded-full bg-emerald-100">
            <div
              className="h-full rounded-full bg-emerald-600 transition-all"
              style={{ width: `${loading ? 0 : status?.progress_percentage ?? 0}%` }}
            />
          </div>
        </section>

        {error && (
          <div role="alert" className="mt-5 flex flex-col gap-3 rounded-xl border border-red-200 bg-red-50 p-4 text-sm text-red-800 sm:flex-row sm:items-center sm:justify-between">
            <p>{error}</p>
            <button
              type="button"
              onClick={() => void refreshStatus()}
              className="inline-flex min-h-10 items-center justify-center gap-2 rounded-lg border border-red-300 px-3 font-semibold hover:bg-red-100"
            >
              <RefreshCw size={15} /> Retry
            </button>
          </div>
        )}

        <div className="mt-8 space-y-3">
          {steps.map((step, index) => {
            const stepStatus = status?.steps[step.key];
            const done = Boolean(stepStatus?.completed);
            const isTracked = step.key !== 'ai_insights';
            return (
              <article
                key={step.key}
                className="flex flex-col gap-3 rounded-2xl border border-slate-200 bg-white p-4 shadow-sm sm:flex-row sm:items-center sm:gap-4 sm:p-5"
              >
                <div className="flex min-w-0 flex-1 items-start gap-3">
                  <span className="mt-0.5 shrink-0 text-emerald-600" aria-hidden="true">
                    {loading ? <Loader2 size={22} className="animate-spin" /> : done ? <CheckCircle2 size={22} /> : <Circle size={22} className="text-slate-300" />}
                  </span>
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <p className={done ? 'text-sm font-bold text-emerald-800' : 'text-sm font-bold text-slate-900'}>
                        {index + 1}. {step.title}
                      </p>
                      <span className="rounded-full bg-slate-100 px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-slate-500">
                        {step.required ? 'Required' : 'Optional'}
                      </span>
                    </div>
                    <p className="mt-1 text-xs leading-5 text-slate-500">{step.description}</p>
                    {!loading && !error && step.key === 'ai_insights' && (
                      <p className="mt-1 text-[11px] text-slate-400">Visit tracking is not available yet.</p>
                    )}
                    {!loading && !error && isTracked && done && (
                      <p className="mt-1 text-[11px] font-medium text-emerald-700">Verified from your restaurant data</p>
                    )}
                  </div>
                </div>
                <Link
                  href={step.href}
                  className="inline-flex min-h-10 w-full shrink-0 items-center justify-center gap-2 rounded-xl border border-slate-200 px-4 py-2 text-xs font-bold text-slate-700 hover:border-emerald-300 hover:text-emerald-700 sm:w-auto"
                >
                  {step.key === 'ai_insights' ? 'Explore' : 'Open'} <ArrowRight size={13} />
                </Link>
              </article>
            );
          })}
        </div>

        {status?.completed && !loading && (
          <div className="mt-6 rounded-xl border border-emerald-200 bg-white p-4 text-sm text-emerald-800" role="status">
            Your required setup is complete. You can continue exploring the optional steps.
          </div>
        )}

        <div className="mt-8 flex flex-col gap-3 sm:flex-row sm:flex-wrap">
          <Link href="/dashboard" className="inline-flex min-h-11 items-center justify-center rounded-xl bg-emerald-600 px-5 py-3 text-sm font-bold text-white hover:bg-emerald-700">
            Go to Dashboard
          </Link>
          <Link href="/settings" className="inline-flex min-h-11 items-center justify-center rounded-xl border border-slate-200 bg-white px-5 py-3 text-sm font-bold text-slate-700 hover:border-emerald-300">
            Configure Settings
          </Link>
        </div>
      </div>
    </main>
  );
}
