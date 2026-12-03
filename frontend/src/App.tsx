import { lazy, Suspense } from 'react'
import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { ThemeProvider } from '@/hooks/useTheme'
import { AuthProvider, useAuth } from '@/hooks/useAuth'
import { ToastProvider } from '@/hooks/useToast'
import { AppShell } from '@/components/layout/AppShell'
import { LoadingState } from '@/components/ui/Primitives'
import { LoginPage } from '@/pages/LoginPage'
import { HomePage } from '@/pages/HomePage'
import { SearchPage } from '@/pages/SearchPage'
import { AssetsPage } from '@/pages/AssetsPage'
import { AssetDetailPage } from '@/pages/AssetDetailPage'
import { TagsPage } from '@/pages/TagsPage'
import { JobsPage } from '@/pages/JobsPage'
import { SettingsPage } from '@/pages/SettingsPage'
import { StoragePage } from '@/pages/StoragePage'
import { DuplicatesPage } from '@/pages/DuplicatesPage'
import { OcrPage } from '@/pages/OcrPage'

const InboxPage = lazy(() => import('@/pages/InboxPage').then(({ InboxPage }) => ({ default: InboxPage })))
const AutomationsPage = lazy(() =>
  import('@/pages/AutomationsPage').then(({ AutomationsPage }) => ({ default: AutomationsPage })),
)
const ActivityPage = lazy(() =>
  import('@/pages/ActivityPage').then(({ ActivityPage }) => ({ default: ActivityPage })),
)
const HealthPage = lazy(() =>
  import('@/pages/HealthPage').then(({ HealthPage }) => ({ default: HealthPage })),
)

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      retry: 1,
      staleTime: 10_000,
      refetchOnWindowFocus: false,
    },
  },
})

function ProtectedRoutes() {
  const { user, loading } = useAuth()

  if (loading) {
    return (
      <div className="h-full flex items-center justify-center">
        <LoadingState label="正在验证会话…" />
      </div>
    )
  }

  if (!user) {
    return <LoginPage />
  }

  return (
    <AppShell>
      <Routes>
        <Route path="/" element={<HomePage />} />
        <Route path="/search" element={<SearchPage />} />
        <Route path="/inbox" element={
          <Suspense fallback={<LoadingState label="正在打开智能收件箱…" />}>
            <InboxPage />
          </Suspense>
        } />
        <Route path="/automations" element={
          <Suspense fallback={<LoadingState label="正在打开自动化规则…" />}>
            <AutomationsPage />
          </Suspense>
        } />
        <Route path="/activity" element={
          <Suspense fallback={<LoadingState label="正在打开动态与审计…" />}>
            <ActivityPage />
          </Suspense>
        } />
        <Route path="/health" element={
          <Suspense fallback={<LoadingState label="正在打开系统健康…" />}>
            <HealthPage />
          </Suspense>
        } />
        <Route path="/assets" element={<AssetsPage />} />
        <Route path="/assets/:assetId" element={<AssetDetailPage />} />
        <Route path="/tags" element={<TagsPage />} />
        <Route path="/duplicates" element={<DuplicatesPage />} />
        <Route path="/ocr" element={<OcrPage />} />
        <Route path="/storage" element={<StoragePage />} />
        <Route path="/jobs" element={<JobsPage />} />
        <Route path="/settings" element={<SettingsPage />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </AppShell>
  )
}

export function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <ThemeProvider>
        <ToastProvider>
          <AuthProvider>
            <BrowserRouter>
              <ProtectedRoutes />
            </BrowserRouter>
          </AuthProvider>
        </ToastProvider>
      </ThemeProvider>
    </QueryClientProvider>
  )
}
