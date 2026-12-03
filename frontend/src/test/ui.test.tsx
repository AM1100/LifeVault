import { describe, expect, it, vi } from 'vitest'
import { act, render, screen, fireEvent } from '@testing-library/react'
import { ThemeProvider } from '@/hooks/useTheme'
import { AuthProvider } from '@/hooks/useAuth'
import { LoginPage } from '@/pages/LoginPage'

vi.mock('@/lib/api', () => ({
  ApiError: class ApiError extends Error {
    status: number
    constructor(status: number, _code: string, message: string) {
      super(message)
      this.status = status
    }
  },
  api: {
    auth: {
      me: vi.fn().mockRejectedValue(new Error('unauth')),
      login: vi.fn(),
      logout: vi.fn(),
    },
  },
}))

describe('LoginPage & ThemeProvider', () => {
  it('renders login form, validates empty password, and toggles dark/light theme', async () => {
    await act(async () => {
      render(
        <ThemeProvider>
          <AuthProvider>
            <LoginPage />
          </AuthProvider>
        </ThemeProvider>,
      )
    })

    expect(screen.getByText('LifeVault')).toBeInTheDocument()
    expect(document.documentElement.getAttribute('data-theme')).toBe('dark')

    const toggleBtn = screen.getByLabelText('切换主题')
    fireEvent.click(toggleBtn)
    expect(document.documentElement.getAttribute('data-theme')).toBe('light')

    const submitBtn = screen.getByRole('button', { name: /登录 LifeVault/ })
    fireEvent.click(submitBtn)
    expect(screen.getByRole('alert')).toHaveTextContent('请输入用户名和密码')
  })
})
